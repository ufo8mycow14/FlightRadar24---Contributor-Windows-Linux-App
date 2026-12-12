#!/usr/bin/env bash
set -euo pipefail

# Install the unpacked Linux bundle into this user's home directory.
source_dir="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/OmniRadar}"
if [[ ! -x "$source_dir/OmniRadar" || ! -d "$source_dir/runtime" ]]; then
  echo 'Pass the unpacked OmniRadar application directory as the first argument.' >&2
  exit 2
fi
home="${HOME:?HOME is not set}"
target="$home/.local/opt/OmniRadar"
desktop_dir="${XDG_DATA_HOME:-$home/.local/share}/applications"
mkdir -p "$target" "$desktop_dir"
cp -a "$source_dir/." "$target/"
chmod 0755 "$target/OmniRadar"
cat > "$desktop_dir/omniradar.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=OmniRadar
Comment=Combining Land Air & Sea — local ADS-B and AIS map
Exec=$target/OmniRadar
Terminal=false
Categories=Utility;Science;
StartupWMClass=OmniRadar
EOF
chmod 0644 "$desktop_dir/omniradar.desktop"

rules="$target/runtime/rtl-sdr-udev.rules"
if [[ -f "$rules" ]]; then
  read -r -p 'Install the bundled RTL-SDR USB permission rules? This uses sudo to write /etc/udev/rules.d. [y/N] ' answer
  if [[ "$answer" =~ ^[Yy]$ ]]; then
    destination=/etc/udev/rules.d/99-omniradar-rtl-sdr.rules
    legacy=/etc/udev/rules.d/99-flightradar24-rtl-sdr.rules
    if [[ -f "$legacy" && ! -e "$destination" ]]; then
      destination="$legacy"
    fi
    sudo install -m 0644 "$rules" "$destination"
    sudo udevadm control --reload-rules
    sudo udevadm trigger --subsystem-match=usb
  fi
fi

echo 'OmniRadar is installed. Launch it from the applications menu or run:'
printf '  %q\n' "$target/OmniRadar"
