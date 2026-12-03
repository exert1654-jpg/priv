"""
tablero_utils.py  -  Módulos para "Tablero Comercial PYME"

Contiene:
  1) Mapeador dinámico de columnas (sugerencia automática + selectores)
  2) Detección de productos clavo (sin ventas hace X días)
  3) Login por cliente (contraseñas hasheadas en st.secrets + vencimiento de abono)
  4) Utilidades de memoria (límite de tamaño, tipos livianos)

Generar el hash de una contraseña nueva:
    python tablero_utils.py
"""
import difflib
import gc
import hashlib
import hmac
import io
import re
import secrets
import time
import unicodedata
from datetime import date

import pandas as pd
import streamlit as st

# ----------------------------------------------------------------------------
# Esquema esperado por el resto de la app
# ----------------------------------------------------------------------------
OBLIGATORIAS = ["Fecha", "Producto", "Cantidad", "Precio_Unitario"]
OPCIONALES = ["Categoria", "Costo_Unitario", "Stock_Actual", "Stock_Minimo", "Comprobante"]
SIN_COLUMNA = "— No tengo esta columna —"

# Nombres con los que los sistemas de caja suelen llamar a cada campo
ALIAS = {
    "Fecha": ["fecha", "fecha venta", "fecha comprobante", "fecha emision",
              "emision", "fec", "dia", "date"],
    "Producto": ["producto", "detalle", "descripcion", "articulo", "item",
                 "concepto", "nombre", "denominacion"],
    "Cantidad": ["cantidad", "cant", "unidades", "uni", "qty"],
    "Precio_Unitario": ["precio unitario", "precio unit", "precio", "importe",
                        "valor unitario", "p unitario", "precio venta", "pvp"],
    "Categoria": ["categoria", "rubro", "familia", "linea", "grupo", "seccion"],
    "Costo_Unitario": ["costo unitario", "costo unit", "precio costo", "costo",
                       "p costo"],
    "Stock_Actual": ["stock actual", "stock", "existencia", "saldo", "disponible"],
    "Stock_Minimo": ["stock minimo", "stock min", "minimo", "punto de pedido"],
    "Comprobante": ["comprobante", "nro comprobante", "numero comprobante", "n comprobante",
                    "ticket", "nro ticket", "factura", "nro factura", "numero", "nro"],
}


# ============================================================================
# 1) MAPEADOR DINÁMICO DE COLUMNAS
# ============================================================================
def _norm(txt) -> str:
    """minúsculas, sin tildes, sin símbolos: 'Precio_Unit.' -> 'precio unit'"""
    txt = unicodedata.normalize("NFKD", str(txt)).encode("ascii", "ignore").decode()
    txt = re.sub(r"[^a-z0-9]+", " ", txt.lower())
    return txt.strip()


def sugerir_mapeo(columnas) -> dict:
    """Devuelve {campo_estandar: columna_del_cliente o None} sin repetir columnas."""
    originales = {_norm(c): c for c in columnas}
    usadas, mapeo = set(), {}
    for campo in OBLIGATORIAS + OPCIONALES:
        elegida = None
        # 1) coincidencia exacta con algún alias (en orden de prioridad)
        for alias in ALIAS[campo]:
            if alias in originales and originales[alias] not in usadas:
                elegida = originales[alias]
                break
        # 2) coincidencia aproximada
        if elegida is None:
            candidatos = [n for n, o in originales.items() if o not in usadas]
            for alias in ALIAS[campo]:
                parecido = difflib.get_close_matches(alias, candidatos, n=1, cutoff=0.8)
                if parecido:
                    elegida = originales[parecido[0]]
                    break
        if elegida is not None:
            usadas.add(elegida)
        mapeo[campo] = elegida
    return mapeo


def ui_mapeador(df_raw: pd.DataFrame, key: str = "map"):
    """
    Dibuja los selectores. Devuelve (mapeo, importe_es_total) o None si falta
    algo obligatorio o hay una columna asignada dos veces.
    """
    columnas = list(df_raw.columns)
    sugerido = sugerir_mapeo(columnas)

    with st.expander("🔗 Vincular columnas de tu archivo", expanded=True):
        st.caption("Detectamos las columnas automáticamente. Corregí las que no coincidan.")
        st.dataframe(df_raw.head(5))

        mapeo = {}
        col1, col2 = st.columns(2)
        for i, campo in enumerate(OBLIGATORIAS + OPCIONALES):
            obligatoria = campo in OBLIGATORIAS
            opciones = columnas if obligatoria else [SIN_COLUMNA] + columnas
            sug = sugerido.get(campo)
            idx = opciones.index(sug) if sug in opciones else 0
            etiqueta = campo.replace("_", " ") + (" *" if obligatoria else "")
            with (col1 if i % 2 == 0 else col2):
                elegido = st.selectbox(etiqueta, opciones, index=idx, key=f"{key}_{campo}")
            mapeo[campo] = None if elegido == SIN_COLUMNA else elegido

        importe_es_total = st.checkbox(
            "La columna de precio es el IMPORTE TOTAL de la línea (no el precio por unidad)",
            key=f"{key}_total",
            help="Marcalo si tu sistema exporta 'Importe' = cantidad × precio.",
        )

    usadas = [v for v in mapeo.values() if v]
    repetidas = {c for c in usadas if usadas.count(c) > 1}
    if repetidas:
        st.error(f"Estás usando la misma columna más de una vez: {', '.join(map(str, repetidas))}")
        return None
    faltan = [c for c in OBLIGATORIAS if not mapeo.get(c)]
    if faltan:
        st.error(f"Falta vincular: {', '.join(faltan)}")
        return None
    return mapeo, importe_es_total


def aplicar_mapeo(df_raw: pd.DataFrame, mapeo: dict) -> pd.DataFrame:
    """Devuelve solo las columnas vinculadas, con los nombres estándar."""
    inverso = {v: k for k, v in mapeo.items() if v}
    return df_raw[list(inverso.keys())].rename(columns=inverso).copy()


# ============================================================================
# 2) PRODUCTOS CLAVO
# ============================================================================
def productos_clavo(df: pd.DataFrame, dias: int = 90):
    """
    Productos cuya última venta es anterior a (fecha más reciente del archivo - dias).
    Se mide contra la última fecha del archivo y no contra 'hoy', así funciona
    aunque el cliente suba un export de hace unas semanas.
    Usar el df COMPLETO (sin filtrar por el rango del sidebar).

    Devuelve (tabla, dias_de_historial).
    """
    fecha_ref = df["Fecha"].max()
    historial = (fecha_ref - df["Fecha"].min()).days
    ordenado = df.sort_values("Fecha")

    resumen = ordenado.groupby("Producto", observed=True).agg(
        Ultima_Venta=("Fecha", "max"),
        Unidades_Vendidas=("Cantidad", "sum"),
    )
    if "Stock_Actual" in df.columns:
        resumen["Stock_Actual"] = ordenado.groupby("Producto", observed=True)["Stock_Actual"].last()
    if "Costo_Unitario" in df.columns:
        resumen["Costo_Unitario"] = ordenado.groupby("Producto", observed=True)["Costo_Unitario"].last()
    if "Categoria" in df.columns:
        resumen["Categoria"] = ordenado.groupby("Producto", observed=True)["Categoria"].last()

    resumen["Dias_Sin_Venta"] = (fecha_ref - resumen["Ultima_Venta"]).dt.days
    clavo = resumen[resumen["Dias_Sin_Venta"] >= dias].copy()

    if {"Stock_Actual", "Costo_Unitario"} <= set(clavo.columns):
        clavo["Capital_Inmovilizado"] = (clavo["Stock_Actual"] * clavo["Costo_Unitario"]).round(2)
        clavo = clavo.sort_values("Capital_Inmovilizado", ascending=False)
    else:
        clavo = clavo.sort_values("Dias_Sin_Venta", ascending=False)

    clavo["Ultima_Venta"] = clavo["Ultima_Venta"].dt.date
    return clavo.reset_index(), historial


def a_excel_bytes(df: pd.DataFrame, hoja: str = "Datos") -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        df.to_excel(w, index=False, sheet_name=hoja)
    return buf.getvalue()


def ui_productos_clavo(df: pd.DataFrame):
    """Contenido de una pestaña 'Productos clavo'."""
    st.subheader("Productos clavo")
    st.caption("Artículos que no se venden hace tiempo: plata parada en el estante.")
    dias = st.slider("Considerar clavo si no tuvo ventas hace más de (días)", 30, 365, 90, step=15)

    clavo, historial = productos_clavo(df, dias)
    if historial < dias:
        st.warning(
            f"Tu archivo cubre solo {historial} días. Para detectar productos clavo de "
            f"{dias} días necesitás subir un historial más largo."
        )
        return

    total_prod = df["Producto"].nunique()
    c1, c2, c3 = st.columns(3)
    c1.metric("Productos clavo", f"{len(clavo):,}".replace(",", "."))
    c2.metric("% del catálogo", f"{len(clavo) / max(total_prod, 1) * 100:.0f}%")
    if "Capital_Inmovilizado" in clavo.columns:
        c3.metric("Capital inmovilizado", f"$ {clavo['Capital_Inmovilizado'].sum():,.0f}".replace(",", "."))

    if clavo.empty:
        st.success("No hay productos clavo con este criterio. 👏")
        return
    st.dataframe(clavo, hide_index=True)
    st.download_button("⬇️ Descargar lista en Excel", a_excel_bytes(clavo, "Productos clavo"),
                       file_name="productos_clavo.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    st.caption("Ojo: solo aparecen productos que se vendieron al menos una vez en el archivo. "
               "Los que nunca se vendieron no están en un export de ventas.")


# ============================================================================
# 3) LOGIN POR CLIENTE
# ============================================================================
_ITER = 200_000
MAX_INTENTOS = 5
BLOQUEO_SEG = 300


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(8)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), _ITER)
    return f"{salt}${dk.hex()}"


def _verificar(password: str, almacenado: str) -> bool:
    try:
        salt, _ = almacenado.split("$", 1)
    except ValueError:
        return False
    return hmac.compare_digest(hash_password(password, salt), almacenado)


def login(permitir_demo: bool = False):
    """
    Poner al principio de app.py:
        cliente = login()      # frena la app (st.stop) si no hay sesión válida
    Devuelve el dict del cliente: {'usuario', 'nombre', 'rubro', ...}
    """
    if st.session_state.get("cliente"):
        with st.sidebar:
            st.write(f"👤 **{st.session_state['cliente']['nombre']}**")
            if st.button("Cerrar sesión"):
                for k in list(st.session_state.keys()):
                    del st.session_state[k]
                gc.collect()
                st.rerun()
        return st.session_state["cliente"]

    st.title("📊 Tablero Comercial PYME")
    try:
        clientes = st.secrets.get("clientes", {})
    except Exception:          # sin secrets.toml (desarrollo local)
        clientes = {}

    bloqueado_hasta = st.session_state.get("bloqueado_hasta", 0)
    if time.time() < bloqueado_hasta:
        st.error("Demasiados intentos. Probá de nuevo en unos minutos.")
        st.stop()

    with st.form("login"):
        usuario = st.text_input("Usuario").strip().lower()
        password = st.text_input("Contraseña", type="password")
        enviar = st.form_submit_button("Ingresar")

    if enviar:
        datos = clientes.get(usuario)
        # Se calcula el hash siempre, exista o no el usuario (evita enumerar usuarios)
        almacenado = datos["password_hash"] if datos else hash_password("dummy", "00000000")
        ok = _verificar(password, almacenado) and datos is not None

        if not ok:
            st.session_state["intentos"] = st.session_state.get("intentos", 0) + 1
            if st.session_state["intentos"] >= MAX_INTENTOS:
                st.session_state["bloqueado_hasta"] = time.time() + BLOQUEO_SEG
                st.session_state["intentos"] = 0
            st.error("Usuario o contraseña incorrectos.")
        else:
            hasta = datos.get("activo_hasta")
            if hasta and date.fromisoformat(str(hasta)) < date.today():
                st.error("Tu abono está vencido. Contactá a tu proveedor para renovarlo.")
            else:
                st.session_state["cliente"] = {
                    "usuario": usuario,
                    "nombre": datos.get("nombre", usuario),
                    "rubro": datos.get("rubro"),
                }
                st.session_state["intentos"] = 0
                st.rerun()

    if permitir_demo:
        st.divider()
        st.caption("¿Todavía no sos cliente? Mirá cómo funciona con datos de ejemplo.")
        if st.button("👀 Ver demostración"):
            st.session_state["cliente"] = {"usuario": "demo", "nombre": "Demostración",
                                           "rubro": None, "demo": True}
            st.rerun()
    st.stop()


# ============================================================================
# 4) MEMORIA
# ============================================================================
MAX_MB = 20


def archivo_permitido(archivo, max_mb: int = MAX_MB) -> bool:
    if archivo.size > max_mb * 1024 * 1024:
        st.error(f"El archivo pesa más de {max_mb} MB. Exportalo por períodos más cortos "
                 f"o guardalo como .csv (ocupa mucha menos memoria que Excel).")
        return False
    return True


def leer_archivo(archivo) -> pd.DataFrame:
    """Lee CSV (detectando separador/codificación) o Excel."""
    nombre = archivo.name.lower()
    if nombre.endswith(".csv"):
        for enc in ("utf-8-sig", "latin-1"):
            try:
                archivo.seek(0)
                return pd.read_csv(archivo, sep=None, engine="python", encoding=enc)
            except UnicodeDecodeError:
                continue
        raise ValueError("No pude leer el CSV (codificación desconocida).")
    archivo.seek(0)
    return pd.read_excel(archivo)  # .xlsx con openpyxl, .xls requiere xlrd


def optimizar_memoria(df: pd.DataFrame) -> pd.DataFrame:
    """Tipos livianos: textos repetidos -> category, cantidades -> float32.
    (Los precios quedan en float64 para no perder precisión al sumar.)"""
    for c in ("Producto", "Categoria"):
        if c in df.columns:
            df[c] = df[c].astype("category")
    for c in ("Cantidad", "Stock_Actual", "Stock_Minimo"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce").astype("float32")
    return df


if __name__ == "__main__":
    import getpass
    pw = getpass.getpass("Contraseña a hashear: ")
    print("\npassword_hash =", f'"{hash_password(pw)}"')
