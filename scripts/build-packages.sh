#!/usr/bin/env bash
# Build dist/proton-porter_<ver>_amd64.deb (needs dpkg-deb) or dist/proton-porter-<ver>-1.x86_64.rpm (needs rpmbuild).
# Usage: scripts/build-packages.sh deb|rpm
# Puts proton_porter/_logscan.abi3.so in when it's there (CI builds it on an old glibc so every distro can load it).
set -euo pipefail
cd "$(dirname "$0")/.."
kind=${1:?deb or rpm}
ver=$(python3 -c 'import re;print(re.search(r"__version__ = \"(.+)\"", open("proton_porter/__init__.py").read())[1])')
summary="Add Windows games to Steam with Proton"
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT

# The same files for both: the app in /usr/share (no Python-version path), a launcher, desktop file, icon.
install -d "$root/usr/share/proton-porter" "$root/usr/bin"
cp -r proton_porter "$root/usr/share/proton-porter/"
find "$root" -name __pycache__ -prune -exec rm -rf {} +
cat > "$root/usr/bin/proton-porter" <<'SH'
#!/bin/sh
PYTHONPATH=/usr/share/proton-porter${PYTHONPATH:+:$PYTHONPATH} exec python3 -m proton_porter "$@"
SH
chmod 755 "$root/usr/bin/proton-porter"
install -Dm644 data/io.github.xmilon.ProtonPorter.desktop -t "$root/usr/share/applications"
install -Dm644 data/io.github.xmilon.ProtonPorter.svg -t "$root/usr/share/icons/hicolor/scalable/apps"
install -Dm644 LICENSE -t "$root/usr/share/licenses/proton-porter"
mkdir -p dist

if [ "$kind" = deb ]; then
  install -d "$root/DEBIAN"
  cat > "$root/DEBIAN/control" <<EOF
Package: proton-porter
Version: $ver
Architecture: amd64
Maintainer: Xmilon <noreply@github.com>
Depends: python3 (>= 3.10), python3-gi, python3-vdf, gir1.2-gtk-4.0, gir1.2-adw-1 (>= 1.4)
Recommends: steam | steam-installer, protontricks, p7zip-full
Section: games
Priority: optional
Homepage: https://github.com/Xmilon/proton-porter
Description: $summary
 Sets up DLL overrides, saves and collections for Windows games run through Proton.
EOF
  dpkg-deb --root-owner-group --build "$root" "dist/proton-porter_${ver}_amd64.deb"
elif [ "$kind" = rpm ]; then
  top=$(mktemp -d)
  cat > "$top/proton-porter.spec" <<EOF
Name: proton-porter
Version: $ver
Release: 1
Summary: $summary
License: MIT
URL: https://github.com/Xmilon/proton-porter
Requires: python3 >= 3.10, python3-gobject, python3-vdf
# Fedora ships the GObject bindings with gtk4/libadwaita; openSUSE packages them apart (typelib-1_0-*)
Requires: (gtk4 or libgtk-4-1), (libadwaita >= 1.4 or libadwaita-1-0 >= 1.4)
Requires: (typelib-1_0-Gtk-4_0 if libgtk-4-1), (typelib-1_0-Adw-1 if libadwaita-1-0)
Recommends: protontricks, p7zip
%global debug_package %{nil}
%global __brp_python_bytecompile %{nil}
%description
Sets up DLL overrides, saves and collections for Windows games run through Proton.
%install
cp -a $root/usr %{buildroot}/
%files
/usr/bin/proton-porter
/usr/share/proton-porter
/usr/share/applications/io.github.xmilon.ProtonPorter.desktop
/usr/share/icons/hicolor/scalable/apps/io.github.xmilon.ProtonPorter.svg
%license /usr/share/licenses/proton-porter/LICENSE
EOF
  rpmbuild -bb --target x86_64 --define "_topdir $top" "$top/proton-porter.spec" >/dev/null
  cp "$top"/RPMS/x86_64/*.rpm dist/
  rm -rf "$top"
else
  echo "deb or rpm" >&2; exit 2
fi
ls -la dist
