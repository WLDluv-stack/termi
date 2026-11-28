# 🌍 Globo Terráqueo en Terminal

![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)
![Platform](https://img.shields.io/badge/platform-Linux%20%7C%20macOS-lightgrey)

Aplicación interactiva en Python puro (sin dependencias externas) que renderiza un globo terráqueo 3D en la terminal. Se mueve automáticamente con rotación continua, se controla con las flechas del teclado y adapta sus colores, efectos visuales e información según el clima de cada país.

## 🎬 Demo

![Demo de termi](assets/demo.gif)

[Ver el video completo (mp4)](assets/demo.mp4)

## 📦 Instalación

**Requisitos:**

- Python 3.10+
- Una terminal compatible con UTF-8 (para modo Braille y Bloques; también incluye modo ASCII)
- Sin dependencias externas: usa únicamente la biblioteca estándar (`curses`, `math`, `time`, `urllib.request`)

**Pasos:**

```bash
git clone https://github.com/WLDluv-stack/termi.git
cd termi
python3 globo.py
```

No hay nada más que instalar: no usa `pip` ni `requirements.txt`.

## Clima por país

- **Biomas y clima estacional integrados**: funciona sin conexión usando el bioma y la estación del año de 37 países y regiones de todos los continentes (`Tropical`, `Desértico`, `Sabana`, `Mediterráneo`, `Templado`, `Boreal`, `Polar`).
- **Clima en tiempo real (Open-Meteo)**: al iniciar en modo interactivo, consulta en segundo plano la temperatura actual, nubosidad y condición meteorológica de cada país (si no hay conexión, continúa con el modelo estacional sin bloquear la interfaz).
- **Cambios visuales en el globo**:
  - **Despejado / Calor**: tonos según bioma (verde esmeralda tropical, arena/ámbar en desiertos o calor extremo ≥ 31 °C, verde pino boreal, blanco glaciar polar).
  - **Nieve o ≤ 0 °C**: superficie blanca/celeste con copos animados.
  - **Lluvia**: tonos verde-azulado/cian con gotas animadas.
  - **Nublado / Niebla**: bruma y nubosidad suave sobre el país.
  - **Tormenta**: tonos oscuros de tormenta con destellos breves.
- **País en foco**: la barra inferior muestra en tiempo real el país bajo el centro del globo, su tipo de clima, temperatura, condición y porcentaje de nubes, además de la temperatura junto a las ciudades visibles.

## Ejecución

```bash
python3 globo.py
```

Opciones útiles desde línea de comandos:

```bash
python3 globo.py --mode braille    # Modo Braille HD (por defecto)
python3 globo.py --mode blocks     # Modo Bloques de color (1x2 subpíxeles)
python3 globo.py --mode ascii      # Modo ASCII clásico
python3 globo.py --speed 40        # Velocidad de auto-rotación (°/s)
python3 globo.py --no-auto         # Iniciar con auto-rotación pausada
python3 globo.py --no-live         # Solo modelo estacional (sin red)
python3 globo.py --no-climate      # Mapa clásico sin efectos de clima
python3 globo.py --show-controls   # Mostrar la barra de controles desde el inicio
python3 globo.py --lat 20 --lon -99 --snapshot  # Vista estática rápida
```

## Controles interactivos

Por defecto la barra de controles permanece oculta para dar más espacio al globo; presiona `i` para mostrarla u ocultarla en cualquier momento.

| Tecla | Acción |
| --- | --- |
| `i` | Mostrar / ocultar barra de controles |
| `↑` `↓` `←` `→` (o `WASD` / `HJKL`) | Rotar el globo manualmente |
| `Espacio` o `p` | Activar / pausar auto-rotación |
| `,` / `.` | Disminuir / aumentar velocidad de auto-rotación |
| `f` | Invertir sentido de auto-rotación |
| `+` / `-` | Acercar / alejar (zoom) |
| `v` | Alternar entre vista de **Clima por país** y **Mapa clásico** |
| `t` | Actualizar clima en vivo desde Open-Meteo |
| `m` | Cambiar modo de renderizado (`Braille HD` → `Bloques` → `ASCII`) |
| `g` | Mostrar / ocultar cuadrícula (meridianos y paralelos) |
| `c` | Mostrar / ocultar ciudades y su temperatura |
| `n` | Activar / desactivar sombreado día/noche |
| `r` o `0` | Restablecer vista y rotación por defecto |
| `Ctrl+Esc`, `Esc` o `q` | Salir |

## Pruebas

```bash
python3 -m unittest discover -s tests -v
```

## 📄 Licencia

Este proyecto está bajo la licencia **GNU General Public License v3.0 (GPL-3.0)**, una licencia copyleft: puedes usar, modificar y compartir el código, siempre que las versiones derivadas se distribuyan bajo la misma licencia. Ver el archivo [LICENSE](LICENSE) para el texto completo.
