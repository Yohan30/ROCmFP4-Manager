#!/bin/bash
# Force GPU clock to max for Radeon Strix Halo
# Detects the AMD GPU card dynamically and reads the max valid SCLK
# from pp_od_clk_voltage (hardcoding 3100 fails: OD_RANGE max is 3075).

CARD=$(ls -d /sys/class/drm/card*/device/pp_od_clk_voltage 2>/dev/null | head -1 | sed 's|/device/pp_od_clk_voltage||')

if [ -z "$CARD" ]; then
    echo "ERREUR: Aucun GPU AMD trouvé"
    exit 1
fi

echo "GPU detecte: $CARD"

# Lire la frequence max valide depuis OD_RANGE (ex: "SCLK: 600Mhz 3075Mhz")
MAX_MHZ=$(awk '/OD_RANGE/{f=1} f && /SCLK:/{gsub(/[^0-9]/, "", $NF); print $NF; exit}' "$CARD/device/pp_od_clk_voltage")
if [ -z "$MAX_MHZ" ]; then
    MAX_MHZ=3075
fi
echo "Frequence max detectee: ${MAX_MHZ} MHz"

# Passer en mode manual
echo "manual" > "$CARD/device/power_dpm_force_performance_level"

# OverDrive: forcer min = max = MAX_MHZ
echo "s 0 ${MAX_MHZ}" > "$CARD/device/pp_od_clk_voltage"
echo "s 1 ${MAX_MHZ}" >> "$CARD/device/pp_od_clk_voltage"
echo "c" >> "$CARD/device/pp_od_clk_voltage"

echo "GPU clock forced to:"
cat "$CARD/device/pp_dpm_sclk"
