"""Datos de demostración parecidos a un PC real (para tests y capturas de la interfaz)."""
from __future__ import annotations


def _dev(name, device_id, cls, maker="", version="", date="", code=0, hwid=None, signer="Microsoft Windows Hardware Compatibility Publisher", ignored=False, inf="oem1.inf"):
    hw = hwid or device_id.rsplit("\\", 1)[0]
    return {"name": name, "device_id": device_id, "manufacturer": maker, "class": cls, "hardware_id": hw,
            "hardware_ids": [hw], "error_code": code, "status": "OK" if code == 0 else "Error", "present": code != 45,
            "driver_version": version, "driver_date": date, "driver_provider": maker, "inf_name": inf,
            "signed": True, "signer": signer, "ignored": ignored}


GPU = "PCI\\VEN_10DE&DEV_2C05&SUBSYS_51721458&REV_A1\\4&2283F625&0&0019"
WIFI = "PCI\\VEN_14C3&DEV_0616&SUBSYS_E0E01A3B&REV_00\\4&1A2B3C4D&0&00E4"
ETH = "PCI\\VEN_10EC&DEV_8125&SUBSYS_87D71043&REV_05\\01000000684CE00000"
AUDIO = "HDAUDIO\\FUNC_01&VEN_10EC&DEV_0897&SUBSYS_10438882&REV_1001\\5&2D3E1F&0&0001"
IGPU = "PCI\\VEN_1002&DEV_164E&SUBSYS_88771043&REV_C1\\4&9A1B2C&0&0041"
SSD = "SCSI\\DISK&VEN_NVME&PROD_SAMSUNG_SSD_990\\5&1F2E3D4C&0&000000"


def devices() -> list[dict]:
    d = [
        _dev("NVIDIA GeForce RTX 5070 Ti", GPU, "Display", "NVIDIA", "32.0.15.7652", "2025-05-28", inf="oem61.inf"),
        _dev("AMD Radeon(TM) Graphics", IGPU, "Display", "Advanced Micro Devices, Inc.", "32.0.21013.1000", "2025-03-11"),
        _dev("MediaTek Wi-Fi 6E MT7922 160MHz PCIe Adapter", WIFI, "Net", "MediaTek, Inc.", "3.3.0.908", "2024-11-02", code=43, inf="oem42.inf"),
        _dev("Realtek Gaming 2.5GbE Family Controller", ETH, "Net", "Realtek", "1125.21.903.2024", "2024-09-03"),
        _dev("Realtek High Definition Audio", AUDIO, "MEDIA", "Realtek", "6.0.9600.1", "2023-11-20", inf="oem9.inf"),
        _dev("Samsung SSD 990 PRO 1TB", SSD, "DiskDrive", "(Unidades de disco estándar)", "10.0.26100.1", "2006-06-21",
             signer="Microsoft Windows"),
        _dev("AMD Ryzen 5 7600 6-Core Processor", "ACPI\\AUTHENTICAMD_-_AMD64_FAMILY_25\\_0", "Processor", "AMD",
             "10.0.26100.1", "2006-06-21", signer="Microsoft Windows"),
        _dev("Mando inalámbrico Xbox", "USB\\VID_045E&PID_0B12\\3039373130313231", "XboxComposite", "Microsoft",
             "10.0.26100.1", "2006-06-21", code=45, signer="Microsoft Windows"),
        _dev("Xbox Wireless Adapter", "USB\\VID_045E&PID_02FE\\6&2A9B&0&3", "XboxComposite", "Microsoft",
             "1.0.46.1", "2019-12-04", ignored=True),
        _dev("Controladora RGB (PawnIO)", "ROOT\\PAWNIO\\0000", "System", "PawnIO", "1.0.0.0", "2025-02-14",
             signer="namazso"),
        _dev("Dispositivo desconocido", "ACPI\\AMDI0052\\0", "", "", "", "", code=28),
    ]
    for i, n in enumerate(["Concentrador raíz USB (USB 3.0)", "Dispositivo compuesto USB", "Hub USB genérico",
                           "Controladora de host extensible AMD USB 3.20"]):
        d.append(_dev(n, f"USB\\ROOT_HUB30\\4&{i}", "USB", "(Controladora de host USB estándar)", "10.0.26100.1",
                      "2006-06-21", signer="Microsoft Windows"))
    for i, n in enumerate(["Teclado HID", "Mouse compatible con HID", "Dispositivo de entrada USB",
                           "Dispositivo de control del consumidor compatible con HID"]):
        d.append(_dev(n, f"HID\\VID_046D&PID_C5{i}\\7&1&0", "HIDClass", "Microsoft", "10.0.26100.1", "2006-06-21",
                      signer="Microsoft Windows"))
    for i, n in enumerate(["Controlador de memoria AMD", "Temporizador del sistema", "Botón de encendido ACPI",
                           "Puente PCI estándar", "Procesador de seguridad AMD PSP 11.0", "Interfaz del motor de administración"]):
        d.append(_dev(n, f"PCI\\VEN_1022&DEV_14{i}0\\3&2411E6FE&0&0{i}", "System", "AMD", "10.0.26100.1",
                      "2006-06-21", signer="Microsoft Windows"))
    for i, n in enumerate(["Altavoces (Realtek)", "Micrófono (Realtek)"]):
        d.append(_dev(n, f"SWD\\MMDEVAPI\\{{0.0.{i}.00000000}}", "AudioEndpoint", "Microsoft", "10.0.26100.1",
                      "2006-06-21", signer="Microsoft Windows"))
    d.append(_dev("Monitor PnP genérico", "DISPLAY\\GSM5BBF\\5&1&0&UID4352", "Monitor", "(Monitores estándar)",
                  "10.0.26100.1", "2006-06-21", signer="Microsoft Windows"))
    return d


def updates() -> list[dict]:
    return [
        {"update_id": "a1", "title": "NVIDIA - Display - 32.0.15.8157", "provider": "NVIDIA", "model": "NVIDIA GeForce RTX 5070 Ti",
         "class": "Display", "hardware_id": GPU.rsplit("\\", 1)[0], "date": "2025-10-14", "size_mb": 702.4},
        {"update_id": "a2", "title": "Realtek Semiconductor Corp. - MEDIA - 6.0.9733.1", "provider": "Realtek",
         "model": "Realtek High Definition Audio", "class": "MEDIA", "hardware_id": AUDIO.rsplit("\\", 1)[0],
         "date": "2025-02-03", "size_mb": 41.0},
    ]


def runtimes() -> list[dict]:
    return [
        {"id": "Microsoft.VCRedist.2015+.x64", "name": "Visual C++ 2015-2022 (x64)", "installed": True, "upgradable": True},
        {"id": "Microsoft.VCRedist.2015+.x86", "name": "Visual C++ 2015-2022 (x86)", "installed": True, "upgradable": False},
        {"id": "Microsoft.DirectX", "name": "DirectX End-User Runtime", "installed": True, "upgradable": False},
        {"id": "Microsoft.DotNet.DesktopRuntime.6", "name": ".NET Desktop Runtime 6", "installed": False, "upgradable": False},
        {"id": "Microsoft.DotNet.DesktopRuntime.8", "name": ".NET Desktop Runtime 8", "installed": True, "upgradable": False},
    ]


def hardware() -> dict:
    return {"cpu": {"name": "AMD Ryzen 5 7600 6-Core Processor", "cores": 6, "threads": 12},
            "ram": {"total_gb": 32, "speed": 6000},
            "board": {"manufacturer": "ASUSTeK COMPUTER INC.", "product": "PRIME B650M-A WIFI II"},
            "disks": [{"name": "Samsung SSD 990 PRO 1TB", "device_id": SSD, "size_gb": 1000}],
            "gpus": [{"name": "NVIDIA GeForce RTX 5070 Ti", "device_id": GPU, "maker": "NVIDIA"},
                     {"name": "AMD Radeon(TM) Graphics", "device_id": IGPU, "maker": "Advanced Micro Devices, Inc."}],
            "net": [{"name": "MediaTek Wi-Fi 6E MT7922", "device_id": WIFI, "kind": "wifi", "connected": False},
                    {"name": "Realtek Gaming 2.5GbE", "device_id": ETH, "kind": "ethernet", "connected": True}],
            "audio": [{"name": "Realtek High Definition Audio", "device_id": AUDIO}]}
