//! Scans a Proton log the way `proton_porter.diagnose.scan_text` does and returns the same dict.
//! Only the scanning lives here; the advice stays in Python.

use pyo3::prelude::*;
use pyo3::types::PyDict;
use regex::Regex;
use std::sync::OnceLock;

struct Res {
    import: Regex,
    import_fail: Regex,
    exc: Regex,
    mod_in_line: Regex,
    mod_in: Regex,
    mod_path: Regex,
    seh_exc: Regex,
    seh_frame: Regex,
    native_load: Regex,
    load_fail: Regex,
    vulkan: Regex,
    eac: Regex,
}

// Same patterns as diagnose.py; (?i) there is re.I.
fn res() -> &'static Res {
    static R: OnceLock<Res> = OnceLock::new();
    R.get_or_init(|| Res {
        import: Regex::new(r#"(?i)err:module:import_dll\s+Library\s+(\S+)\s+\(which is needed by\s+"([^"]+)"\)\s+not found"#).unwrap(),
        import_fail: Regex::new(r"(?i)err:module:LdrInitializeThunk\s+Importing dlls for '([^']+)' failed, status ([0-9a-fx]+)").unwrap(),
        exc: Regex::new(r"(?i)(?:wine: )?(Unhandled (?:exception|page fault)[^\n]*)").unwrap(),
        mod_in_line: Regex::new(r"(?i)([\w.\-]+\.(?:exe|dll|drv|sys))\+0x[0-9a-f]+").unwrap(),
        mod_in: Regex::new(r"(?i)\bin\s+([\w.\-]+)\s+\(").unwrap(),
        mod_path: Regex::new(r"(?i)\([A-Za-z]:\\[^)]*?([\w.\-]+\.(?:exe|dll))\)").unwrap(),
        seh_exc: Regex::new(r"(?i)seh:dispatch_exception backtrace: --- Exception (0x[0-9a-f]+)").unwrap(),
        seh_frame: Regex::new(r#"(?i)seh:virtual_unwind backtrace: [0-9a-f]+: L"([^"]+)"\s*\+\s*([0-9a-f]+)"#).unwrap(),
        native_load: Regex::new(r#"(?i)loaddll:build_module Loaded L"([^"]+)" at \S+: native"#).unwrap(),
        load_fail: Regex::new(r"(?i)(?:err:module:\w+|wine): (?:could not load|Library|failed to load)\s+([^\s,;:]+)").unwrap(),
        vulkan: Regex::new(r"(?i)(Could not load vulkan|vkCreateInstance failed|No Vulkan|failed to create (?:d3d|vulkan) device|DXVK: .*Failed to create|VK_ERROR_\w+)").unwrap(),
        eac: Regex::new(r"(?i)(EasyAntiCheat|EOS|BEService|BattlEye)[^\n]*(fail|error|not (?:found|running))").unwrap(),
    })
}

const SYSTEM_MODULES: [&str; 6] = ["ntdll.dll", "kernel32.dll", "kernelbase.dll", "win32u.dll", "user32.dll", "ucrtbase.dll"];

/// Python's str.splitlines() for \n and \r\n endings.
/// shortcut: a lone \r (or \x0b, \x0c, \x85...) is not a line break here; Proton logs don't use them.
fn lines(text: &str) -> Vec<&str> {
    text.split('\n').map(|l| l.strip_suffix('\r').unwrap_or(l)).collect()
}

type Seh = (String, Vec<(String, String)>);

fn exc(r: &Res, text: &str, ls: &[&str]) -> Option<(String, Vec<String>)> {
    // The first match is on the first matching line ([^\n]* never crosses one), so search the text once.
    let m = r.exc.captures(text)?;
    let start = m.get(0).unwrap().start();
    let line_no = text[..start].bytes().filter(|&b| b == b'\n').count();
    let mut mods: Vec<String> = Vec::new();
    for after in ls.iter().skip(line_no + 1).take(39) {
        let hit = r.mod_in_line.captures(after).or_else(|| r.mod_in.captures(after)).or_else(|| r.mod_path.captures(after));
        if let Some(c) = hit {
            let name = c[1].to_string();
            if !SYSTEM_MODULES.contains(&name.to_lowercase().as_str()) && !mods.contains(&name) {
                mods.push(name);
            }
        }
    }
    Some((m[1].trim_end_matches('\r').to_string(), mods))
}

fn popup(r: &Res, ls: &[&str]) -> Option<Vec<String>> {
    let mut recent: Vec<String> = Vec::new();
    for line in ls {
        if line.contains("loaddll") {
            if let Some(c) = r.native_load.captures(line) {
                let path = &c[1];
                if !path.to_lowercase().starts_with("c:\\windows") {
                    let name = path.replace("\\\\", "\\").rsplit('\\').next().unwrap_or("").to_string();
                    recent.push(name);
                    if recent.len() > 3 {
                        recent.remove(0);
                    }
                }
            }
        }
        if line.contains("NtRaiseHardError") {
            return Some(recent);
        }
    }
    None
}

fn seh(r: &Res, ls: &[&str]) -> Option<Seh> {
    let mut last: Option<Seh> = None;
    let mut cur: Option<(Seh, bool)> = None; // (exception, it is `last`)
    for line in ls {
        if !line.contains("seh:") {
            continue;
        }
        if let Some(c) = r.seh_exc.captures(line) {
            if let Some((e, true)) = cur.take() {
                last = Some(e);
            }
            cur = Some(((c[1].to_lowercase(), Vec::new()), false));
            continue;
        }
        if let (Some(c), Some(((code, frames), is_last))) = (r.seh_frame.captures(line), cur.as_mut()) {
            let off = c[2].trim_start_matches('0');
            frames.push((c[1].to_string(), if off.is_empty() { "0".into() } else { off.into() }));
            if code.starts_with("0xc") {
                *is_last = true;
            }
        }
    }
    if let Some((e, true)) = cur {
        last = Some(e);
    }
    last
}

#[pyfunction]
fn scan_file(py: Python<'_>, path: &str) -> PyResult<Py<PyDict>> {
    let bytes = std::fs::read(path)?;
    let r = res();
    let (imports, import_fails, ex, pop, sh, load_fails, vk, eac) = py.allow_threads(|| {
        let text = String::from_utf8_lossy(&bytes);
        let ls = lines(&text);
        (
            r.import.captures_iter(&text).map(|c| (c[1].to_string(), c[2].to_string())).collect::<Vec<_>>(),
            r.import_fail.captures_iter(&text).map(|c| (c[1].to_string(), c[2].to_string())).collect::<Vec<_>>(),
            exc(r, &text, &ls),
            popup(r, &ls),
            seh(r, &ls),
            r.load_fail.captures_iter(&text).map(|c| c[1].to_string()).collect::<Vec<_>>(),
            r.vulkan.captures(&text).map(|c| c[1].to_string()),
            r.eac.is_match(&text),
        )
    });
    let d = PyDict::new(py);
    d.set_item("imports", imports)?;
    d.set_item("import_fails", import_fails)?;
    d.set_item("exc", ex)?;
    d.set_item("popup", pop)?;
    d.set_item("seh", sh)?;
    d.set_item("load_fails", load_fails)?;
    d.set_item("vulkan", vk)?;
    d.set_item("eac", eac)?;
    Ok(d.unbind())
}

#[pymodule]
fn _logscan(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(scan_file, m)?)
}
