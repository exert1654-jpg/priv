"""
app.py - Tablero Comercial PYME

Ejecutar en local:   streamlit run app.py
Archivos del proyecto: app.py, datos.py, tablero_utils.py, requirements.txt
"""
import gc
from datetime import date, timedelta

import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st

from datos import RUBROS, generar_demo, limpiar_datos, plantilla_excel_bytes
from tablero_utils import (a_excel_bytes, aplicar_mapeo, archivo_permitido,
                           leer_archivo, login, optimizar_memoria, ui_mapeador,
                           ui_productos_clavo)

st.set_page_config(page_title="Tablero Comercial PYME", page_icon="📊", layout="wide")

DIAS_SEMANA = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]


# ----------------------------------------------------------------------------
# Formato argentino
# ----------------------------------------------------------------------------
def num(x) -> str:
    return f"{x:,.0f}".replace(",", ".")


def ars(x) -> str:
    return "$ " + num(x)


def estilo(fig):
    """Separadores argentinos (1.234,5) y márgenes compactos para celular."""
    fig.update_layout(separators=",.", margin=dict(l=10, r=10, t=50, b=10), legend_title_text="")
    return fig


# ----------------------------------------------------------------------------
# Acceso
# ----------------------------------------------------------------------------
cliente = login(permitir_demo=True)
es_demo = bool(cliente.get("demo"))

# ----------------------------------------------------------------------------
# Barra lateral: rubro y fuente de datos
# ----------------------------------------------------------------------------
st.sidebar.header("⚙️ Configuración")
rubros = list(RUBROS)
idx_rubro = rubros.index(cliente["rubro"]) if cliente.get("rubro") in rubros else 0
rubro = st.sidebar.selectbox("Rubro", rubros, index=idx_rubro)
etq = RUBROS[rubro]

if es_demo:
    fuente = "Datos de ejemplo"
    st.sidebar.info("Estás viendo datos ficticios de demostración.")
else:
    fuente = st.sidebar.radio("Datos a analizar", ["Mis archivos", "Datos de ejemplo"])


# ----------------------------------------------------------------------------
# Obtención de datos
# ----------------------------------------------------------------------------
def cargar_demo(rubro_):
    clave = f"demo::{rubro_}::{date.today()}"
    if clave not in st.session_state:
        for k in [k for k in st.session_state if str(k).startswith("demo::")]:
            del st.session_state[k]
        d, _ = limpiar_datos(generar_demo(rubro_))
        st.session_state[clave] = optimizar_memoria(d)
    return st.session_state[clave], []


def cargar_real(rubro_):
    st.sidebar.download_button(
        "⬇️ Descargar plantilla Excel", plantilla_excel_bytes(rubro_),
        file_name=f"plantilla_{rubro_.split()[0].lower()}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    archivo = st.sidebar.file_uploader("Subí tu Excel o CSV de ventas", type=["xlsx", "xls", "csv"])
    if archivo is None:
        st.title("📊 " + cliente["nombre"])
        st.info("Subí en la barra lateral el archivo que exportás de tu sistema de caja o de "
                "Mercado Pago. Si no sabés cómo armarlo, descargá la plantilla.")
        st.caption("🔒 Tus datos se procesan solo durante esta sesión y no se guardan.")
        st.stop()
    if not archivo_permitido(archivo):
        st.stop()

    firma = (archivo.name, archivo.size)
    if st.session_state.get("firma") != firma:           # archivo nuevo: reiniciar
        for k in ("raw", "df_real", "avisos"):
            st.session_state.pop(k, None)
        st.session_state["firma"] = firma

    if "df_real" not in st.session_state:
        st.title("📊 " + cliente["nombre"])
        if "raw" not in st.session_state:
            try:
                st.session_state["raw"] = leer_archivo(archivo)
            except Exception as e:
                st.error(f"No pude leer el archivo: {e}")
                st.stop()

        resultado = ui_mapeador(st.session_state["raw"], key=f"map{abs(hash(firma))}")
        if st.button("✅ Analizar mis datos", type="primary", disabled=resultado is None):
            mapeo, importe_es_total = resultado
            try:
                d = aplicar_mapeo(st.session_state["raw"], mapeo)
                d, avisos = limpiar_datos(d, importe_es_total)
            except Exception as e:
                st.error(str(e))
                st.stop()
            st.session_state["df_real"] = optimizar_memoria(d)
            st.session_state["avisos"] = avisos
            st.session_state.pop("raw", None)            # liberar el archivo crudo
            gc.collect()
            st.rerun()
        st.stop()

    if st.sidebar.button("🔗 Cambiar vinculación de columnas"):
        st.session_state.pop("df_real", None)
        st.session_state.pop("avisos", None)
        st.rerun()
    return st.session_state["df_real"], st.session_state.get("avisos", [])


df, avisos = cargar_demo(rubro) if fuente == "Datos de ejemplo" else cargar_real(rubro)

# ----------------------------------------------------------------------------
# Filtros
# ----------------------------------------------------------------------------
fmin, fmax = df["Fecha"].min().date(), df["Fecha"].max().date()
rango = st.sidebar.date_input(
    "Período", value=(max(fmin, fmax - timedelta(days=29)), fmax),
    min_value=fmin, max_value=fmax, format="DD/MM/YYYY")
if not (isinstance(rango, (tuple, list)) and len(rango) == 2):
    st.info("Elegí la fecha de inicio y la de fin del período.")
    st.stop()
ini, fin = rango

categorias = sorted(df["Categoria"].astype(str).unique())
sel_cat = st.sidebar.multiselect("Categorías", categorias, default=categorias)
if not sel_cat:
    st.warning("Elegí al menos una categoría.")
    st.stop()

df_cat = df[df["Categoria"].isin(sel_cat)]                         # todas las fechas
mask = (df_cat["Fecha"] >= pd.Timestamp(ini)) & (df_cat["Fecha"] <= pd.Timestamp(fin))
d = df_cat[mask]

tiene_costo = "Ganancia" in df.columns and df["Ganancia"].notna().any()
margen_manual = 30.0
if not tiene_costo:
    margen_manual = st.sidebar.number_input("Margen estimado (%)", 0.0, 95.0, 30.0, step=1.0,
                                            help="Tu archivo no trae costos, así que la ganancia se estima con este margen.")

if avisos:
    with st.sidebar.expander("Resumen de la carga"):
        for a in avisos:
            st.write("• " + a)

st.title("📊 " + ("Demostración" if es_demo else cliente["nombre"]) + f" · {rubro}")
if d.empty:
    st.warning("No hay ventas en el período elegido.")
    st.stop()


# ----------------------------------------------------------------------------
# KPIs
# ----------------------------------------------------------------------------
def calcular_kpis(x: pd.DataFrame) -> dict:
    fact = float(x["Importe"].sum())
    unid = float(x["Cantidad"].sum())

    tickets = x["Comprobante"].nunique() if "Comprobante" in x.columns else 0
    if tickets:
        etiqueta_ticket = "Ticket promedio"
    else:
        tickets, etiqueta_ticket = len(x), "Venta promedio por renglón"
    ticket = fact / tickets if tickets else 0.0

    if tiene_costo and x["Ganancia"].notna().any():
        con_costo = x[x["Ganancia"].notna()]
        gan = float(con_costo["Ganancia"].sum())
        base = float(con_costo["Importe"].sum())
        margen = gan / base * 100 if base else 0.0
    else:
        margen = margen_manual
        gan = fact * margen / 100
    return {"fact": fact, "unid": unid, "ticket": ticket, "etq_ticket": etiqueta_ticket,
            "gan": gan, "margen": margen}


def delta(actual: float, previo):
    if previo is None or previo == 0:
        return None
    return f"{(actual - previo) / abs(previo) * 100:+.1f}% vs período anterior"


k = calcular_kpis(d)

dias_periodo = (fin - ini).days + 1
prev_ini, prev_fin = ini - timedelta(days=dias_periodo), ini - timedelta(days=1)
kp = None
if prev_ini >= fmin:
    dp = df_cat[(df_cat["Fecha"] >= pd.Timestamp(prev_ini)) & (df_cat["Fecha"] <= pd.Timestamp(prev_fin))]
    if not dp.empty:
        kp = calcular_kpis(dp)

c1, c2, c3, c4 = st.columns(4)
c1.metric("Facturación total", ars(k["fact"]), delta(k["fact"], kp and kp["fact"]))
c2.metric("Unidades vendidas", num(k["unid"]), delta(k["unid"], kp and kp["unid"]))
c3.metric(k["etq_ticket"], ars(k["ticket"]), delta(k["ticket"], kp and kp["ticket"]))
c4.metric(f"Ganancia estimada ({k['margen']:.0f}%)", ars(k["gan"]), delta(k["gan"], kp and kp["gan"]))
if not tiene_costo:
    st.caption("La ganancia es una estimación con el margen de la barra lateral. "
               "Si tu archivo incluye costos, se calcula exacta.")

tab_ventas, tab_prod, tab_stock, tab_clavo = st.tabs(
    ["📈 Ventas", f"🏷️ {etq['items'].capitalize()}", "📦 Stock", "🧊 Productos clavo"])

# ----------------------------------------------------------------------------
# Ventas
# ----------------------------------------------------------------------------
with tab_ventas:
    serie = d.set_index("Fecha")["Importe"].resample("D").sum()
    evo = pd.DataFrame({"Facturación": serie,
                        "Media móvil 7 días": serie.rolling(7, min_periods=1).mean()}).reset_index()
    fig = px.line(evo, x="Fecha", y=["Facturación", "Media móvil 7 días"],
                  title="Evolución diaria de la facturación")
    fig.update_layout(yaxis_tickprefix="$ ", yaxis_title=None, xaxis_title=None)
    st.plotly_chart(estilo(fig))

    col_a, col_b = st.columns(2)
    with col_a:
        por_cat = (d.groupby("Categoria", observed=True)["Importe"].sum()
                   .sort_values().reset_index())
        por_cat["Categoria"] = por_cat["Categoria"].astype(str)
        fig = px.bar(por_cat, x="Importe", y="Categoria", orientation="h",
                     title="Facturación por categoría")
        fig.update_layout(xaxis_tickprefix="$ ", xaxis_title=None, yaxis_title=None)
        st.plotly_chart(estilo(fig))
    with col_b:
        dow = (d.groupby(d["Fecha"].dt.dayofweek)["Importe"].sum()
               .reindex(range(7), fill_value=0))
        por_dia = pd.DataFrame({"Día": DIAS_SEMANA, "Importe": dow.values})
        fig = px.bar(por_dia, x="Día", y="Importe", title="¿Qué días se vende más?")
        fig.update_layout(yaxis_tickprefix="$ ", xaxis_title=None, yaxis_title=None)
        st.plotly_chart(estilo(fig))

# ----------------------------------------------------------------------------
# Productos
# ----------------------------------------------------------------------------
with tab_prod:
    agr = d.groupby("Producto", observed=True).agg(Importe=("Importe", "sum"),
                                                   Unidades=("Cantidad", "sum")).reset_index()
    agr["Producto"] = agr["Producto"].astype(str)

    col_a, col_b = st.columns(2)
    with col_a:
        top = agr.nlargest(10, "Importe").sort_values("Importe")
        fig = px.bar(top, x="Importe", y="Producto", orientation="h",
                     title=f"Top 10 {etq['items']} por facturación")
        fig.update_layout(xaxis_tickprefix="$ ", xaxis_title=None, yaxis_title=None)
        st.plotly_chart(estilo(fig))
    with col_b:
        top = agr.nlargest(10, "Unidades").sort_values("Unidades")
        fig = px.bar(top, x="Unidades", y="Producto", orientation="h",
                     title=f"Top 10 {etq['items']} por unidades vendidas")
        fig.update_layout(xaxis_title=None, yaxis_title=None)
        st.plotly_chart(estilo(fig))

# ----------------------------------------------------------------------------
# Stock
# ----------------------------------------------------------------------------
with tab_stock:
    if not {"Stock_Actual", "Stock_Minimo"} <= set(df.columns):
        st.info("Tu archivo no trae stock actual y mínimo. Vinculá esas columnas "
                "(botón «Cambiar vinculación de columnas») para ver el semáforo de stock.")
    else:
        snap = (df_cat.sort_values("Fecha").groupby("Producto", observed=True).last()
                [["Categoria", "Stock_Actual", "Stock_Minimo"]]
                .dropna(subset=["Stock_Actual", "Stock_Minimo"]).reset_index())
        snap["Producto"] = snap["Producto"].astype(str)
        snap["Categoria"] = snap["Categoria"].astype(str)
        snap["Estado"] = np.select(
            [snap["Stock_Actual"] <= 0, snap["Stock_Actual"] < snap["Stock_Minimo"]],
            ["🔴 Sin stock", "🟠 Bajo el mínimo"], default="🟢 OK")

        n_rojo = int((snap["Estado"] == "🔴 Sin stock").sum())
        n_naranja = int((snap["Estado"] == "🟠 Bajo el mínimo").sum())
        n_verde = int((snap["Estado"] == "🟢 OK").sum())
        m1, m2, m3 = st.columns(3)
        m1.metric("🔴 Sin stock", n_rojo)
        m2.metric("🟠 Bajo el mínimo", n_naranja)
        m3.metric("🟢 OK", n_verde)

        multiplo = st.slider("Reponer hasta (veces el stock mínimo)", 1.0, 3.0, 2.0, step=0.5)
        snap["Cantidad_a_Pedir"] = np.ceil(
            (snap["Stock_Minimo"] * multiplo - snap["Stock_Actual"]).clip(lower=0)).astype(int)

        ver_todos = st.checkbox("Mostrar también los que están OK")
        tabla = snap if ver_todos else snap[snap["Estado"] != "🟢 OK"]
        tabla = tabla.sort_values(["Estado", "Stock_Actual"])
        if tabla.empty:
            st.success("Todo el stock está por encima del mínimo. 👏")
        else:
            st.dataframe(tabla, hide_index=True)
            reposicion = snap[snap["Estado"] != "🟢 OK"][
                ["Producto", "Categoria", "Stock_Actual", "Stock_Minimo", "Cantidad_a_Pedir"]]
            st.download_button(
                "⬇️ Descargar lista de reposición (Excel)",
                a_excel_bytes(reposicion, "Reposición"), file_name="reposicion_proveedores.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        st.caption("El stock es el último valor registrado de cada producto en el archivo.")

# ----------------------------------------------------------------------------
# Productos clavo (usa todo el historial, no solo el período elegido)
# ----------------------------------------------------------------------------
with tab_clavo:
    ui_productos_clavo(df_cat)

st.divider()
st.caption("🔒 Tus datos se procesan solo mientras dura esta sesión y no se guardan en ningún servidor.")
