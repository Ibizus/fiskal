# Instalación

Esta guía te lleva de cero a Fiskal funcionando. Sirve para Linux, macOS y
Windows. English: [Installation](installation.md).

## Requisitos

Necesitas tres herramientas: git, Python 3.12 o superior y uv. Abre una
terminal (en Windows, PowerShell) y comprueba cada una:

```bash
git --version
python3 --version   # en Windows: python --version
uv --version
```

Cada comando muestra una versión. Si alguno falla, instala esa herramienta:

- **git**: <https://git-scm.com/downloads>
- **Python 3.12+**: <https://www.python.org/downloads/>. En Windows, marca
  «Add python.exe to PATH» en el instalador.
- **uv**: <https://docs.astral.sh/uv/getting-started/installation/>
  - Linux y macOS: `curl -LsSf https://astral.sh/uv/install.sh | sh`
  - Windows: `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`

Cierra y vuelve a abrir la terminal tras instalar, y comprueba de nuevo.

## Instalar

1. Descarga Fiskal:

   ```bash
   git clone https://github.com/Ibizus/fiskal.git
   cd fiskal
   ```

2. Instálalo. Necesita internet y tarda un minuto:

   ```bash
   uv sync
   ```

## Arrancar

En la carpeta `fiskal`, ejecuta (el mismo comando en todos los sistemas):

```bash
uv run streamlit run src/fiskal/ui/launcher.py
```

El navegador abre Fiskal. Si no, abre tú la dirección: normalmente
<http://localhost:8501>. Si ese puerto está ocupado, Streamlit usa el siguiente
libre (8502 en adelante) y también abre el navegador. La terminal no muestra la
dirección.

Para parar, pulsa `Ctrl+C` en la terminal.

Para arrancar otra vez, abre una terminal, entra con `cd fiskal` y ejecuta el
comando de arranque.

## Siguiente

Lee la [guía de uso](usage.es.md). Tus datos se quedan en tu ordenador. Mira el
[directorio de perfil local](profile-directory.md) (en inglés).
