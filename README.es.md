<p align="center">
  <img src="assets/branding/logo.svg" width="130" alt="Logo de Mapache">
</p>
<h1 align="center">Mapache</h1>
<p align="center"><b>Libera espacio, mira qué llena tu disco, quita programas sin dejar restos y revisa tu seguridad.</b><br>
Una sola herramienta de terminal para Windows y Linux. Sin dependencias de terceros.</p>

<p align="center">
  <a href="https://github.com/nytrek/mapache/actions/workflows/tests.yml"><img src="https://github.com/nytrek/mapache/actions/workflows/tests.yml/badge.svg" alt="pruebas"></a>
  <a href="https://github.com/nytrek/mapache/releases/latest"><img src="https://img.shields.io/github/v/release/nytrek/mapache?color=22C990" alt="última versión"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-3A4250" alt="Windows 10 y 11">
  <img src="https://img.shields.io/badge/Linux-Arch%20primero-3A4250" alt="Linux, Arch primero">
  <a href="LICENSE"><img src="https://img.shields.io/badge/licencia-MIT-3A4250" alt="licencia MIT"></a>
</p>
<p align="center">
  <a href="#instalar">Instalar</a> · <a href="#qué-hace">Qué hace</a> · <a href="#seguridad">Seguridad</a> ·
  <a href="#cómo-funciona">Cómo funciona</a> · <a href="README.md">English</a>
</p>

<p align="center"><img src="assets/demo/clean.es.gif" width="800" alt="Liberando 10 GB de cachés en Linux en tres pasos"></p>
<p align="center"><sub>Grabado en Linux con un usuario de demostración y archivos inventados.</sub></p>

## Por qué Mapache

- **Tú decides.** Explica cada cosa, enseña la lista exacta y espera a que confirmes.
- **Puedes practicar.** Con `--simulate` recorres todo sin cambiar nada.
- **Usa la herramienta correcta.** `pacman`, `paccache` y `journalctl` en Linux; desinstaladores oficiales, DISM y
  VBoxManage en Windows.
- **Es rápido.** Un escáner en Rust lee el disco. En el PC Linux del autor, 1,5 millones de archivos tardan de 1 a 4
  segundos.
- **Es privado.** Sin cuentas ni telemetría.

## Instalar

### Linux

Necesitas Python 3.12+ y `make`. Descarga el archivo (x86_64) de la
[última versión](https://github.com/nytrek/mapache/releases/latest); ya incluye el escáner:

```bash
tar xzf mapache-linux-x86_64.tar.gz
cd mapache-linux-x86_64
sudo make install
mapache
```

<details><summary>Compilarlo desde el código</summary>

También necesitas Rust (en Arch: `sudo pacman -S --needed rust make`).

```bash
git clone https://github.com/nytrek/mapache
cd mapache
make                 # compila el escáner, sin sudo
sudo make install    # instala en /usr/local
```
</details>

Para quitarlo, ejecuta `sudo make uninstall` en la misma carpeta.

### Windows

Descarga `mapache.exe` de la [última versión](https://github.com/nytrek/mapache/releases/latest) y ábrelo. No necesitas
Python.

El archivo no está firmado, así que SmartScreen o tu antivirus pueden avisarte. GitHub Actions lo compila desde este
repositorio; compara su hash con el de `SHA256SUMS.txt` en la misma versión:

```powershell
Get-FileHash mapache.exe
```

<details><summary>Ejecutarlo desde el código</summary>

Con Python 3.12+:

```powershell
git clone https://github.com/nytrek/mapache
cd mapache
python -m mapache
```

También puedes hacer doble clic en `Mapache.bat`. Sin el escáner en Rust usa uno más lento en Python.
</details>

## Qué hace

| | Linux | Windows |
|---|:---:|:---:|
| **Liberar espacio**: cachés, basura, duplicados, descargas grandes | ✓ | ✓ |
| **Analizar disco**: carpetas, tipos de archivo, juegos, archivos más grandes | ✓ | ✓ |
| **Explorar carpetas** por tamaño y mandar cosas a la papelera | ✓ | — |
| **Programas**: desinstalar y limpiar lo que dejan | ✓ | ✓ |
| **Auditoría de seguridad**, solo lectura | ✓ | ✓ |
| **Hardening**, reversible | previsto | ✓ |
| **Privacidad**: telemetría, anuncios y políticas del navegador | previsto | ✓ |
| **Optimización**: inicio, tareas y plan de energía | previsto | ✓ |

En Linux, analizar, explorar y limpiar cachés no depende de la distro. Los paquetes y la limpieza del sistema están
hechos para **Arch y sus derivadas** (pacman), además de Flatpak. La interfaz de Linux es más nueva y a pantalla
completa; la de Windows es más sencilla por ahora.

### Mira qué llena tu disco

<p align="center"><img src="assets/demo/disk.es.gif" width="800" alt="Informe de disco y explorador de carpetas en Linux"></p>

### Quita programas sin dejar restos

<p align="center"><img src="assets/demo/programs.es.gif" width="800" alt="Elegir un programa y revisar qué se va a quitar"></p>

- **Linux:** apps de pacman, AUR y Flatpak, paquetes huérfanos y la configuración de programas que ya quitaste. Los
  paquetes críticos (kernel, arranque, escritorio, red) no se ofrecen.
- **Windows:** programas de escritorio y de la Store, con su tamaño real y último uso. Después busca carpetas, claves del
  registro, servicios, tareas y reglas de firewall que hayan quedado, y respalda el registro y las tareas antes de borrar.

### Protege Windows, y deshazlo si cambias de idea

<p align="center"><img src="assets/screenshots/hardening.png" width="760" alt="Ajustes de hardening de Windows por nivel"></p>

La auditoría hace 48 comprobaciones y te da un puntaje. Hardening, Privacidad y Optimización muestran el riesgo de cada
ajuste y qué puede romper, y guardan su valor anterior para que **Deshacer** lo restaure. Antes de aplicar nada, Mapache
le pide a Windows un punto de restauración.

## Usar

Ejecuta `mapache` para ver el menú, o ve directo a una tarea:

```bash
mapache clean            # liberar espacio
mapache disk             # qué ocupa tu disco
mapache programs         # desinstalar programas
mapache audit            # auditoría de seguridad
mapache --simulate       # practicar: no cambia nada
mapache --lang es        # interfaz en español
```

| Solo en Linux | Solo en Windows |
|---|---|
| `mapache explore`: recorrer carpetas por tamaño | `mapache harden`: ajustes de seguridad |
| `mapache disk --all`: todo el sistema | `mapache privacy`: telemetría y navegadores |
| `mapache disk --path DIR`: una carpeta | `mapache optimize`: inicio y energía |

En Linux, pulsa `?` en las pantallas principales para ver qué hacen y sus teclas.

## Seguridad

- No se borra ni cambia nada hasta que lo eliges y lo confirmas.
- Tus archivos (descargas, duplicados, máquinas virtuales, papelera) nunca vienen marcados.
- **Limpiar es permanente.** En Linux, el explorador y los restos de programas usan la papelera, así que puedes
  recuperarlos.
- En Linux, `sudo` se usa solo para tareas del sistema. Mapache trata tus archivos con tu usuario, no sigue enlaces
  simbólicos y no borra dentro de otros discos montados.
- En Windows, nunca desactiva Microsoft Defender.

La auditoría revisa la configuración habitual: no es un antivirus, y ninguna herramienta sustituye a tus copias de
seguridad. Para reportar una vulnerabilidad, mira [SECURITY.md](SECURITY.md).

## Cómo funciona

| Parte | Linux | Windows |
|---|---|---|
| Escáner (Rust, sin dependencias) | recorrido de carpetas en paralelo, sin `unsafe` | lee directamente la tabla de archivos de NTFS |
| Interfaz y lógica (Python, biblioteca estándar) | `mapache/linux` | `mapache/windows` |
| Configuración y registros | `~/.config/mapache`, `~/.local/state/mapache` | `%APPDATA%\Mapache` |

Si falta el escáner en Rust o no puede leer el disco, lo sustituye uno más lento en Python, y el informe dice cuál se
usó. En Windows, el escáner rápido necesita permisos de administrador.

## Próximos pasos

- [x] Un solo proyecto para Windows y Linux
- [ ] Hardening, privacidad y optimización en Linux
- [ ] Paquetes de Debian/Ubuntu (apt) y Fedora (dnf)
- [ ] La interfaz a pantalla completa en Windows

## Contribuir

Se agradecen errores, ideas y traducciones: abre un [issue](https://github.com/nytrek/mapache/issues) o lee
[CONTRIBUTING.md](CONTRIBUTING.md) para ver cómo está organizado el código.

## Licencia

[MIT](LICENSE)
