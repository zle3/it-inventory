"""Hardware review checklist and the Lenovo troubleshooting steps for failed items.

Items are stored in DeviceReview.results by key, so items can be added or reworded here without a migration;
never reuse a key for a different check. Each item names a troubleshooting area (TROUBLESHOOTING) whose steps the
review page shows when the item fails: Lenovo support expects them done before opening a hardware service call.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Item:
    key: str
    label: str
    how: str          # what to check and what counts as a pass
    area: str         # TROUBLESHOOTING key
    optional: bool = False  # "N/A" is normal (feature not fitted on every model)


GROUPS: list[tuple[str, list[Item]]] = [
    ("Identity, BIOS and diagnostics", [
        Item("serial_match", "Serial label matches BIOS", "Serial on the bottom label equals the serial in BIOS setup (F1 / Enter at power-on).", "general"),
        Item("bios_unlocked", "No BIOS supervisor / power-on / hard-disk password", "BIOS setup opens without a password and no drive password prompt appears.", "bios_lock"),
        Item("bios_current", "BIOS up to date", "BIOS version recorded below; update it from Lenovo support if older than the current release.", "general"),
        Item("diagnostics", "Lenovo Diagnostics full test passes", "Run Lenovo Diagnostics (F10 at the logo, or Vantage Hardware scan). Record the Result Code and Final Result Code below.", "general"),
    ]),
    ("Power and battery", [
        Item("powers_on", "Powers on", "Turns on from the power button on AC power; power LED lights.", "no_power"),
        Item("posts_boots", "POSTs and boots", "Reaches the Lenovo logo and boots Windows; no beep codes, blinking LED codes or error messages.", "no_power"),
        Item("ac_charging", "Charges from the AC adapter", "Charging indicator on; Windows shows \"Plugged in, charging\" (below the charge threshold).", "charging"),
        Item("usbc_charging", "Charges from each USB-C power port", "A Lenovo USB-C adapter of the model's rated wattage charges it from every USB-C port marked for power.", "charging", optional=True),
        Item("battery_detected", "Battery detected and healthy", "Battery shows in BIOS/Vantage; health (full charge vs design capacity) recorded below.", "battery"),
        Item("battery_not_swollen", "Battery not swollen", "Case sits flat, bottom cover and touchpad not raised, no gaps along the seams.", "battery"),
        Item("ac_adapter", "AC adapter present and undamaged", "Correct-wattage Lenovo adapter, cable not frayed, tip not bent.", "charging"),
    ]),
    ("Display", [
        Item("display_image", "Display shows an image", "Picture at power-on and in Windows at full and minimum brightness.", "display"),
        Item("display_defects", "No lines, dead pixels, flicker or discolouration", "Check full-screen white, black, red, green and blue.", "display"),
        Item("display_touch", "Touchscreen works", "Touch and pen register across the whole panel.", "display", optional=True),
        Item("external_display", "External display output", "An external monitor shows an image over HDMI and USB-C/Thunderbolt.", "ports"),
    ]),
    ("Input", [
        Item("keyboard", "Every key works", "Type every key including the function row, Fn combinations and numeric keypad.", "input"),
        Item("keyboard_backlight", "Keyboard backlight", "Fn+Space cycles the backlight levels.", "input", optional=True),
        Item("touchpad", "Touchpad and buttons", "Pointer moves, tap, click, two-finger scroll; physical buttons click.", "input"),
        Item("trackpoint", "TrackPoint and its buttons", "Pointer moves smoothly without drift; the three buttons work.", "input", optional=True),
    ]),
    ("Storage and memory", [
        Item("storage_detected", "SSD detected", "Drive listed in BIOS with its full capacity.", "storage"),
        Item("storage_health", "SSD health", "Lenovo Diagnostics storage test (SMART) passes.", "storage"),
        Item("memory", "Memory", "Full installed RAM shown in BIOS and Windows; Lenovo Diagnostics memory test passes.", "memory"),
    ]),
    ("Wireless and network", [
        Item("wifi", "Wi-Fi", "Finds networks and connects; no yellow mark in Device Manager.", "wireless"),
        Item("bluetooth", "Bluetooth", "Finds and pairs a Bluetooth device.", "wireless"),
        Item("ethernet", "Ethernet", "RJ45 port (or Lenovo adapter) gets a link and an IP address.", "ports", optional=True),
        Item("wwan", "Mobile broadband (WWAN)", "Modem listed in Device Manager; SIM detected if fitted.", "wwan", optional=True),
    ]),
    ("Audio, camera and biometrics", [
        Item("speakers", "Speakers", "Clear sound from both speakers, no crackle at high volume.", "audio_camera"),
        Item("microphone", "Microphones", "Windows sound settings show input level when speaking.", "audio_camera"),
        Item("headphone_jack", "Headphone/mic jack", "Headset plays and records.", "audio_camera"),
        Item("camera", "Camera", "Camera app shows a clear image with the privacy shutter open.", "audio_camera"),
        Item("ir_camera", "IR camera (Windows Hello face)", "Windows Hello face sign-in can be set up.", "biometrics", optional=True),
        Item("fingerprint", "Fingerprint reader", "A finger can be enrolled and recognised.", "biometrics", optional=True),
    ]),
    ("Ports", [
        Item("usb_a", "USB-A ports", "A USB stick or mouse works in every USB-A port.", "ports"),
        Item("usb_c_data", "USB-C / Thunderbolt data", "A USB-C device or dock works in every USB-C port.", "ports"),
        Item("hdmi", "HDMI", "External monitor works over HDMI.", "ports", optional=True),
        Item("card_reader", "Card reader / smart card", "A card is detected.", "ports", optional=True),
    ]),
    ("Thermal", [
        Item("fan", "Fan", "Fan spins under load without grinding or rattling.", "thermal"),
        Item("temperature", "No overheating", "No thermal shutdown or throttling during a 10-minute load; vents clear of dust.", "thermal"),
    ]),
    ("Physical condition", [
        Item("chassis", "Chassis and covers", "No cracks, dents or missing pieces in the lid, base or bottom cover.", "physical"),
        Item("hinges", "Hinges", "Lid opens smoothly, holds its angle, no cracking at the hinge mounts.", "physical"),
        Item("bezel_glass", "Screen bezel and glass", "No cracks; bezel seated.", "physical"),
        Item("palmrest", "Keyboard deck and palm rest", "No cracks, worn-through keys or lifted keycaps.", "physical"),
        Item("liquid", "No liquid damage", "No residue, sticky keys or corrosion at ports.", "physical"),
        Item("screws_feet", "Screws and rubber feet", "All bottom screws and feet present.", "physical"),
    ]),
]

ITEMS: dict[str, Item] = {i.key: i for _, items in GROUPS for i in items}
RESULTS = {"pass": "Pass", "fail": "Fail", "na": "N/A"}


@dataclass(frozen=True)
class Area:
    title: str
    steps: list[str]
    sources: list[str]
    warning: str = ""


# Lenovo's own troubleshooting for each area, researched 2026-11-02 from Lenovo user guides, Hardware Maintenance
# Manuals and Lenovo Diagnostics guides on download.lenovo.com. pcsupport.lenovo.com articles were not readable
# (bot check), so model-specific details (key combinations, adapter wattage) follow recent ThinkPad guides: check
# the user guide for the exact model. Steps are summaries; the sources hold Lenovo's full wording.
_DL = "https://download.lenovo.com/"
UG_X1 = _DL + "manual/x1_carbon_g12/user_guide/en/help_troubleshoot_or_diagnose_problems.html"
UG_X1_HW = _DL + "manual/x1_carbon_g12/user_guide/en/help_replace_a_hardware_part.html"
UG_X1_SEC = _DL + "manual/x1_carbon_g12/user_guide/en/discover_security_inside_and_out.html"
T14G5 = _DL + "manual/thinkpad_t14g5_t16g3_p14sg5/ug/html_en/en/"
HMM = _DL + "pccbbs/mobiles_pdf/t14_gen4_p14s_gen4_hmm_en.pdf"
UG_T480 = _DL + "pccbbs/mobiles_pdf/t480_ug_en.pdf"
UG_T14S = _DL + "pccbbs/mobiles_pdf/t14s_gen_x13_gen1_ug_en.pdf"
FAQ_T14S = _DL + "pccbbs/pubs/t14s_gen4/ug/html_en/en/Frequently_asked_questions.html"
FAQ_V = _DL + "pccbbs/pubs/v14_v15_gen3/html_en/EN/faq.html"
LDIAG = _DL + "km/media/attachment/lenovo_diagnostics_v4_33_user_guide.pdf"
ADP = "https://static.lenovo.com/au/services/pdfs/lifecycle-adp.pdf"

TROUBLESHOOTING: dict[str, Area] = {
    "general": Area("Before any service call", [
        "Run Lenovo Diagnostics: in Windows, Vantage > Hardware scan (Refresh Modules, then Quick Scan or Customize); "
        "if Windows does not start, connect AC power, power on and press F10 at the logo for UEFI Diagnostics.",
        "If UEFI Diagnostics is not on the machine, make a USB stick with \"Lenovo Diagnostics UEFI Bootable\" "
        "(lenovo.com/diags) and boot it with F12.",
        "Record the Result Code and Final Result Code (or photograph the QR code) and save the diagnostic log.",
        "Install the latest UEFI BIOS and drivers (Vantage > System Update, or pcsupport.lenovo.com).",
        "Clear the error log and rerun the failing test: Lenovo does not replace a part for a single failure that "
        "cannot be reproduced. Loop intermittent tests about 10 times.",
        "Write down the symptom, any error message or code, whether it is constant or intermittent, and how to reproduce it.",
        "Have the machine type/model and serial number ready (bottom label or Vantage).",
    ], [T14G5 + "Diagnose_and_troubleshoot_your_computer.html", T14G5 + "UEFI_Diagnostics_tool_(task).html",
        T14G5 + "Update_the_UEFI_BIOS.html", LDIAG, HMM]),
    "no_power": Area("No power / no POST / unresponsive", [
        "Plug the adapter straight into a wall outlet (no power strip), test the outlet with another device, and check "
        "the adapter, cable and connectors for damage and firm seating.",
        "Hold the power button until the computer turns off, then turn it on again.",
        "If the model has an emergency-reset hole: disconnect AC, push a straightened paper clip into the hole, then "
        "reconnect AC and turn on. Without the hole: disconnect all power and hold the power button about 7 seconds.",
        "Remove every external device (dock, USB devices) and retry on AC only.",
        "Power LED on but screen black: run the LCD self test or connect an external monitor (Display steps).",
        "Beeps on a black screen: decode them with Lenovo Smart Beep (support.lenovo.com/smartbeep) and record the code.",
        "Battery LED blinking amber then white: count the pattern and record the error code (0001 reset error: do the "
        "reset above; 0282 memory; 0288 display; other codes mean system board service).",
        "If the screen is blank while the Esc/F1/F4 LEDs blink, BIOS is retraining memory or recovering: do not press "
        "power, wait a few minutes.",
    ], [FAQ_T14S, UG_T480, HMM, T14G5 + "Battery-charge_LED_indicator_diagnosis.html", T14G5 + "Recover_the_UEFI_BIOS.html", FAQ_V]),
    "battery": Area("Battery", [
        "Check battery status and health in Windows Settings or Vantage; turn off any charge threshold "
        "(Vantage > Power > Battery settings) that stops charging early.",
        "A full battery only starts charging again below about 94%; after long idle periods discharge to about 20% and "
        "recharge fully.",
        "Charge only between 10 and 35 °C; let a hot battery cool to room temperature.",
        "Not charging: discharge to 50% or lower, connect AC and watch the status. Still not charging needs service.",
        "Short runtime: discharge and fully recharge once; if still short, the battery needs replacing.",
        "Will not run on a full battery: turn the computer off for one minute to reset the protection circuit.",
        "Run the battery test in Vantage Hardware scan or UEFI Diagnostics (F10).",
    ], [T14G5 + "Check_the_battery_status.html", T14G5 + "Maximize_the_life_of_the_battery.html", UG_T480, HMM, UG_T14S],
        warning="Stop using a battery that is swollen, damaged, leaking or has deposits on its contacts. Do not open, "
                "puncture or crush it. A built-in battery must be replaced by an authorized technician."),
    "charging": Area("AC adapter / USB-C charging", [
        "Use the adapter that came with the computer, or a Lenovo-certified one of the model's rated wattage.",
        "With AC connected, check Vantage > Power for the adapter: a low-wattage adapter charges slowly or not at all.",
        "Connect only to the USB-C port marked as the power connector.",
        "No plug icon or AC LED: reseat the adapter; turn off, unplug, reconnect and turn on. Still nothing needs service.",
        "The status LED should blink three times when AC is connected; if not, check the cord and its seating.",
        "If it only fails on a dock, connect the adapter straight to the laptop: a dock-only fault points at the dock.",
    ], [T14G5 + "Charge_the_computer_with_ac_power.html", HMM, UG_T480],
        warning="Damage caused by a wrong AC adapter is not covered by the warranty."),
    "display": Area("Display", [
        "Press the display-mode key (or Win+P), raise the brightness, and press Fn or power to wake from sleep.",
        "LCD self test: connect AC, hold power about 7 seconds to turn off, then press Fn + left Ctrl + power together. "
        "Five full-screen solid colours means the panel is OK.",
        "Connect an external monitor: works externally only = LCD suspect; fails on both = system board suspect.",
        "Update the graphics driver; check resolution and refresh rate.",
        "Run the UEFI Diagnostics display test.",
        "Dead pixels: ThinkPad pixel policy treats 3 or more visible defective pixels as a fault (2 or fewer is not).",
    ], [FAQ_T14S, HMM, UG_T480]),
    "input": Area("Keyboard, TrackPoint and touchpad", [
        "Check Fn Lock (Fn+Esc, or Fn+FnLock on newer models; on IdeaPad/V check UEFI Hotkey Mode) if F1-F12 act wrong.",
        "Check the TrackPoint/touchpad is enabled in Mouse or touchpad settings (brief TrackPoint drift after power-on is normal).",
        "Disconnect external keyboards and keypads, then retest.",
        "In Device Manager the keyboard should show \"working properly\"; reinstall the driver through Vantage.",
        "Run the UEFI Diagnostics keyboard and mouse/touch tests.",
        "After a spill: unplug AC and power off at once, do not turn the laptop over, and let it dry completely before "
        "powering on (spill damage is not covered by the base warranty).",
    ], [UG_T480, T14G5 + "Use_the_keyboard_shortcuts.html", FAQ_V, HMM]),
    "storage": Area("SSD", [
        "Record any POST error (2100 not detected, 2110 read error).",
        "In UEFI Startup > Boot, check the drive is in the boot order and not in the Excluded list.",
        "Run the storage tests in UEFI Diagnostics or Vantage (SMART information, bad block check).",
        "Back up any data needed before a drive replacement.",
        "Reseat the SSD only if it is a customer-replaceable part on this model; otherwise Lenovo service does it.",
    ], [UG_X1, HMM, UG_T480, UG_X1_HW],
        warning="A forgotten NVMe drive password cannot be reset by Lenovo: the data is lost and the drive is replaced for a fee."),
    "memory": Area("Memory", [
        "Run the memory test in UEFI Diagnostics (F10) or Vantage Hardware scan.",
        "Intel models: run Lenovo Memory Self Repair (F4 at the logo, or from the F12 menu).",
        "Update to the latest UEFI BIOS.",
        "Record any POST error or LED code 0282 (memory module error).",
        "Only where memory is socketed: test with the factory memory and reseat modules one at a time. Soldered memory "
        "means system board service.",
    ], [HMM, UG_T480]),
    "wireless": Area("Wi-Fi and Bluetooth", [
        "Turn Airplane mode off (airplane key or Windows).",
        "Check you are in range of an access point and the wireless radio is on.",
        "Update the Wi-Fi/Bluetooth driver from Lenovo (Vantage or pcsupport.lenovo.com) or Device Manager.",
        "In UEFI Security > I/O Port Access, check Wireless LAN and Bluetooth are enabled (often disabled by policy).",
        "POST error 1802 (unauthorized network card): only Lenovo-authorized wireless cards work.",
    ], [UG_T480, T14G5 + "What_to_do_if_the_Bluetooth_connection_failed_(task).html"]),
    "audio_camera": Area("Audio and camera", [
        "Check the speaker-mute (F1) and mic-mute (F4) keys; their LED is on when muted, and speaker mute survives a restart.",
        "Set the correct default playback and recording devices in Sound settings.",
        "In Device Manager > Sound, video and game controllers, check the device is enabled; reinstall the Lenovo audio driver.",
        "Low microphone volume: raise Levels/Microphone Boost in the recording device properties.",
        "Camera: slide the privacy shutter (ThinkShutter) open.",
        "In UEFI Security > I/O Port Access, check Integrated camera and Microphone are enabled; reinstall the camera driver.",
        "Run the Vantage or UEFI audio and camera tests where listed.",
    ], [UG_T480, T14G5 + "Use_the_keyboard_shortcuts.html", UG_T14S, UG_X1_SEC]),
    "biometrics": Area("Fingerprint reader and IR camera", [
        "Clean the reader with a dry, soft, lint-free cloth; use a clean, dry finger.",
        "Remove and re-enroll in Settings > Sign-in options (Windows Hello); enroll more than one finger.",
        "Face sign-in: open the privacy shutter and set up Windows Hello face again.",
        "In UEFI Security > I/O Port Access, check the fingerprint reader is enabled.",
        "Run the Vantage/UEFI diagnostics, then call Lenovo.",
    ], [UG_T480, T14G5 + "Log_in_with_fingerprint_recognition_(task).html", UG_X1_SEC]),
    "ports": Area("Ports and docks", [
        "In UEFI Security > I/O Port Access, check the port (USB, Thunderbolt, Ethernet) is enabled; check the "
        "Thunderbolt security level.",
        "USB-C charges but carries no data (Intel models): check USB-C Restricted Mode is off (Fn+U then Fn+S toggles it).",
        "Check the device and driver in Device Manager; run the USB test in diagnostics.",
        "Ethernet: try another known-good cable (Cat5 or better for gigabit) and update the network driver.",
        "External monitor: press the display-mode key, test the monitor on another PC, and use a supported resolution.",
        "Dock: use the dock's own adapter, seat the cable firmly, test without the dock, and update BIOS, drivers and "
        "dock/Thunderbolt firmware (Vantage > System Update).",
    ], [UG_T480, T14G5 + "USB-C_Restricted_Mode_(for_Intel_models_only).html", HMM]),
    "thermal": Area("Fan and temperature", [
        "Check the power mode (Vantage Intelligent Cooling or F8): Best performance is louder and warmer by design.",
        "Use the computer on a hard surface within its operating temperature range; unexpected sleep can be thermal protection.",
        "Update the UEFI BIOS and drivers.",
        "Run the UEFI Diagnostics fan test.",
        "POST \"Fan error\" or \"Thermal sensing error\": shut down at once and have it serviced.",
    ], [T14G5 + "Intelligent_Cooling.html", UG_T480, HMM],
        warning="Do not keep hands or lap on a hot part of the computer for 10 seconds or longer."),
    "physical": Area("Physical and liquid damage", [
        "Liquid: unplug AC and power off at once, do not turn the unit over, and let it dry completely before diagnostics.",
        "Photograph the damage and note when and how it happened.",
        "Check the warranty entitlement, including Accidental Damage Protection (ADP), at pcsupport.lenovo.com/warrantylookup.",
        "Report it to Lenovo as accidental damage, not as a defect.",
    ], [HMM, ADP, FAQ_T14S],
        warning="The base warranty excludes cracked LCDs, broken plastics, latches or connectors from force, liquid "
                "damage, cosmetic damage and wrong-adapter damage. ADP covers drops, spills and LCD damage, only in the "
                "country of purchase."),
    "bios_lock": Area("BIOS passwords and Absolute (Computrace)", [
        "Forgotten supervisor password: Lenovo has no procedure to remove it; an authorized provider replaces the "
        "system board for a fee (not covered by warranty).",
        "Power-on or system management password (no supervisor password set): a technician clears it by removing the "
        "coin-cell and built-in battery.",
        "Hard-disk/NVMe password: cannot be recovered; the drive is replaced for a fee and its data is lost.",
        "Error 0199: the password retry limit was exceeded.",
        "Absolute: check UEFI Computrace Module Activation; deactivate the Absolute Persistence Module before \"Reset "
        "System to Factory Defaults\". \"Permanently Disabled\" cannot be undone.",
    ], [T14G5 + "What_to_do_if_you_forget_your_supervisor_password.html", HMM, UG_T480]),
    "wwan": Area("Mobile broadband", [
        "Turn Airplane mode off and check the nano-SIM is seated in its tray.",
        "In UEFI Security > I/O Port Access, check Wireless WAN is enabled.",
        "Update the WWAN driver from Vantage or pcsupport.lenovo.com.",
        "\"Unauthorized WAN card\" means an unsupported card: only Lenovo-authorized modules work.",
    ], [UG_T480, UG_X1_HW]),
}

# How to open the Lenovo hardware service request once the steps are done (shown on the support call sheet).
SERVICE_REQUEST = Area("Opening the Lenovo service request", [
    "Finish the troubleshooting above; have the symptoms, error/beep codes, Lenovo Diagnostics result codes and log ready.",
    "Have the machine type/model and serial number ready (bottom label, Vantage, or the service QR code).",
    "Check the warranty at pcsupport.lenovo.com/warrantylookup.",
    "Online: pcsupport.lenovo.com > Troubleshoot & Diagnose, then submit an e-ticket. Phone: the number for your "
    "country is at pcsupport.lenovo.com/supportphonelist.",
    "Lenovo covers hardware problem determination and repair, not software, BIOS settings, drivers or non-Lenovo parts.",
    "A customer-replaceable part may be shipped to install yourself; return the old part within 30 days or it may be charged.",
], [UG_X1, UG_X1_HW, T14G5 + "Lenovo_Customer_Support_Center.html"])


def failed(results: dict) -> list[Item]:
    return [i for i in ITEMS.values() if (results.get(i.key) or {}).get("r") == "fail"]


def untested(results: dict) -> list[Item]:
    return [i for i in ITEMS.values() if (results.get(i.key) or {}).get("r") not in RESULTS]
