# WinDriverStudio

Utilidad de mantenimiento para Windows 10 (2004+) y 11 que reúne en una interfaz las herramientas oficiales de Microsoft: WMI, Windows Update, PnPUtil, winget y DISM/SFC.

## Descarga portable

En **Releases** está `WinDriverStudio.exe`: un único archivo que no se instala. Cópialo a cualquier carpeta o USB y ábrelo. Windows pedirá permisos de administrador al abrirlo; si los rechazas, se cierra.

Las preferencias se guardan en una carpeta `config/` **junto al .exe**, así que viajan con él. No escribe nada en AppData ni en el registro (salvo las acciones que tú lances, como la configuración MSI).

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

## Decisiones de seguridad

- **Sin auto-elevación**: solo se lee `IsUserAnAdmin()` para mostrar el modo y avisar.
- **Almacén de controladores**: se eliminan solo paquetes con una versión más nueva del mismo INF y proveedor, y **sin `/uninstall` ni `/force`**, de modo que pnputil rechaza cualquiera en uso. Es más seguro que `pnputil /delete-driver oem*.inf /uninstall`, que además no admite comodines.
- **Punto de restauración**: si el switch está activo y no se puede crear, la acción se cancela.
- **Instalador gráfico local**: se verifica su firma Authenticode antes de ejecutarlo y solo se le pasan argumentos.
- **Servicios**: solo se detienen; el tipo de inicio nunca cambia.

## Comprueba en tu equipo

- **IDs de winget de GPU** (`Ajustes`): los valores por defecto de NVIDIA y AMD pueden cambiar. «Buscar IDs del fabricante» lista los paquetes reales de winget.
- **Instalación limpia**: solo NVIDIA trae parámetros por defecto (`-s -clean -noreboot`). Para AMD e Intel, añade el flag que indique la documentación de su instalador.
- Windows limita la creación de puntos de restauración a uno cada 24 h por defecto.
