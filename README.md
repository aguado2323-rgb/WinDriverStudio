# WinDriverStudio

Utilidad de mantenimiento para Windows 10 (2004+) y 11 que reúne en una interfaz las herramientas oficiales de Microsoft: WMI, Windows Update, PnPUtil, winget y DISM/SFC.

## Descarga portable

En **Releases** está `WinDriverStudio.exe`: un único archivo que no se instala. Cópialo a cualquier carpeta o USB y ábrelo. Windows pedirá permisos de administrador al abrirlo; si los rechazas, se cierra.

Las preferencias se guardan en una carpeta `config/` **junto al .exe**, así que viajan con él. Si esa carpeta no admite escritura (Program Files, USB protegido), usa `%LOCALAPPDATA%\\WinDriverStudio`. No toca el registro salvo en las acciones que tú lances, como la configuración MSI.

La primera vez, SmartScreen puede avisar porque el ejecutable no está firmado: «Más información» > «Ejecutar de todas formas».

Cada push a `main` compila el .exe en GitHub Actions (pestaña Actions > artefacto). Para publicar una versión: `git tag v1.0.0 && git push --tags`.

## Desde el código fuente

```powershell
py -3.11 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Ábrela con **clic derecho > Ejecutar como administrador** para las acciones que modifican el sistema. Sin permisos funciona en *Modo Lectura*: inventario, búsqueda de actualizaciones, auditorías e informes.

## Estructura

| Archivo | Función |
|---|---|
| `main.py` | Arranque, comprobación no intrusiva de permisos |
| `config/settings_manager.py` | `user_settings.json`, `ignore_list.json`, `services_snapshot.json` |
| `core/process.py` | Ejecución de comandos con salida en vivo y pool de hilos con COM inicializado |
| `core/scanner_engine.py` | WMI, Windows Update (drivers), lista de exclusión, inventario JSON, `pnputil /add-driver` |
| `core/gpu_assistant.py` | Detección de GPU, winget, instalador oficial, caché de sombreadores, modo seguro, almacén de drivers |
| `core/runtimes_dism.py` | VC++, DirectX y .NET vía winget, DISM y SFC |
| `core/backup_restore.py` | `Checkpoint-Computer`, `pnputil /export-driver` en .zip y restauración |
| `core/repair_toolkit.py` | Dispositivos con error, audio, red, pantalla y dispositivos desconectados |
| `core/performance_profile.py` | Pausa reversible de servicios, RAM, `SHQueryUserNotificationState` |
| `core/advanced_diagnostics.py` | MSI/prioridad de interrupciones con copia `.reg`, `Get-AuthenticodeSignature`, PyInstaller |
| `ui/app.py` | Interfaz CustomTkinter, tema claro/oscuro, registro de comandos |

## Seguridad

La app se ejecuta como administrador, así que cualquier dato que lea (archivos de configuración, zips, inventarios, salidas de comandos) se trata como no confiable.

- **Sin auto-elevación**: solo se lee `IsUserAnAdmin()` para mostrar el modo y avisar.
- **Ejecutables por ruta absoluta**: `pnputil`, `dism`, `sfc`, `reg`, `netsh`, PowerShell… se lanzan desde `System32`, y winget desde su ruta oficial. Nunca se resuelven por nombre, para evitar que un `pnputil.exe` plantado junto al .exe portable se ejecute como administrador. Los procesos hijos arrancan con `System32` como directorio de trabajo, y desde el código fuente también se quita el directorio actual de la búsqueda de DLL.
- **winget**: siempre contra la fuente oficial `--source winget`, para que una fuente de terceros no pueda suplantar un paquete. Los ID de GPU deben pertenecer al espacio de nombres del fabricante (`Nvidia.`, `AMD.`, `Intel.`), y los runtimes, a una lista cerrada.
- **Instalador gráfico local**: se copia a una carpeta temporal privada, se verifica sobre esa copia que la firma Authenticode es válida y del fabricante (NVIDIA, AMD o Intel) y se ejecuta la copia. Así no se puede sustituir el archivo entre la comprobación y la ejecución. Los parámetros de instalación limpia solo admiten opciones simples (`-s`, `/clean`).
- **Archivos editables**: `services_snapshot.json` solo puede arrancar servicios de la lista permitida. La configuración MSI solo escribe en claves `Enum\PCI`. Los IDs de dispositivo se validan antes de pasarlos a pnputil. Los JSON tienen tamaño máximo y el inventario importado se sanea.
- **Zips de copia**: protección contra *zip-slip*, enlaces simbólicos y bombas zip.
- **Caché de sombreadores**: el borrado no sigue enlaces simbólicos ni uniones NTFS, para que no pueda redirigirse a carpetas del sistema.
- **Almacén de controladores**: solo se borran paquetes con versión más nueva del mismo INF, y sin `/uninstall` ni `/force`.
- **Punto de restauración**: si el switch está activo y no se puede crear, la acción se cancela.
- **Una sola instancia** y **una sola acción de cambio a la vez**: dos instalaciones simultáneas podrían dejar el sistema a medias.
- **Registro** rotativo en `config/logs/` (5 × 1 MB) para diagnosticar incidencias.
- **CI**: permisos mínimos, versiones fijadas, `pip-audit` de dependencias, tests de seguridad en Windows y Dependabot.

## Comprueba en tu equipo

- **IDs de winget de GPU** (`Ajustes`): los valores por defecto de NVIDIA y AMD pueden cambiar. «Buscar IDs del fabricante» lista los paquetes reales de winget.
- **Instalación limpia**: solo NVIDIA trae parámetros por defecto (`-s -clean -noreboot`). Para AMD e Intel, añade el flag que indique la documentación de su instalador.
- Windows limita la creación de puntos de restauración a uno cada 24 h por defecto.
