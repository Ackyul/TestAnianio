"""Punto de entrada para iniciar el Dashboard de Señales de Binance Futuros."""

import uvicorn


def main():
    print("=" * 60)
    print("  Binance Futuros Signal Lab — Dashboard Local")
    print("  Abre en tu navegador: http://127.0.0.1:8000")
    print("=" * 60)
    uvicorn.run("src.server:app", host="127.0.0.1", port=8000, reload=True, reload_dirs=["src"])


if __name__ == "__main__":
    main()
