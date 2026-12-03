"""
reporte.py - Reportes semanales (semana = lunes a domingo)

  - calcular_kpis():      KPIs de un conjunto de ventas (lo usan la app y el reporte)
  - resumen_semana():     arma todos los datos de una semana (sirve para pantalla y PDF)
  - generar_pdf():        PDF de 1-2 páginas con reportlab (liviano: sin navegador ni kaleido)
  - ui_reportes():        pestaña de Streamlit para generar, mirar y descargar
"""
import io
import zipfile
from datetime import date, timedelta
from xml.sax.saxutils import escape

import pandas as pd
import streamlit as st
from reportlab.graphics.charts.barcharts import VerticalBarChart
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (KeepTogether, Paragraph, SimpleDocTemplate,
                                Spacer, Table, TableStyle)

from tablero_utils import productos_clavo

DIAS_SEMANA = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
DIAS_CORTO = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
MAX_REPORTES = 12          # en memoria por sesión


# ----------------------------------------------------------------------------
# Formato argentino
# ----------------------------------------------------------------------------
def _num(x) -> str:
    return f"{x:,.0f}".replace(",", ".")


def _ars(x) -> str:
    return "$ " + _num(x)


def _corto(x) -> str:
    """Para ejes de gráficos: 1.250.000 -> '$ 1,3 M' | 85.000 -> '$ 85 mil'."""
    x = float(x)
    if abs(x) >= 1_000_000:
        return f"$ {x / 1_000_000:.1f} M".replace(".", ",")
    if abs(x) >= 1_000:
        return f"$ {x / 1_000:.0f} mil"
    return f"$ {x:.0f}"


def _prod(n) -> str:
    """1 -> '1 producto' | 3 -> '3 productos'."""
    return f"{int(n)} producto" if int(n) == 1 else f"{int(n)} productos"


def _pct_var(actual, previo):
    if previo is None or previo == 0:
        return None
    return (actual - previo) / abs(previo) * 100


# ----------------------------------------------------------------------------
# KPIs
# ----------------------------------------------------------------------------
def calcular_kpis(x: pd.DataFrame, margen_manual: float = 30.0) -> dict:
    fact = float(x["Importe"].sum())
    unid = float(x["Cantidad"].sum())

    tickets = x["Comprobante"].nunique() if "Comprobante" in x.columns else 0
    if tickets:
        etiqueta_ticket = "Ticket promedio"
    else:
        tickets, etiqueta_ticket = len(x), "Venta promedio por renglón"
    ticket = fact / tickets if tickets else 0.0

    if "Ganancia" in x.columns and x["Ganancia"].notna().any():
        con_costo = x[x["Ganancia"].notna()]
        gan = float(con_costo["Ganancia"].sum())
        base = float(con_costo["Importe"].sum())
        margen = gan / base * 100 if base else 0.0
    else:
        margen = margen_manual
        gan = fact * margen / 100
    return {"fact": fact, "unid": unid, "ticket": ticket, "etq_ticket": etiqueta_ticket,
            "gan": gan, "margen": margen}


# ----------------------------------------------------------------------------
# Semanas
# ----------------------------------------------------------------------------
def semanas_disponibles(df: pd.DataFrame) -> list:
    """Lunes de cada semana con ventas, de la más reciente a la más antigua."""
    lunes = (df["Fecha"] - pd.to_timedelta(df["Fecha"].dt.dayofweek, unit="D")).unique()
    return sorted(pd.to_datetime(lunes), reverse=True)


def rotulo_semana(lunes, fmin, fmax) -> str:
    dom = lunes + timedelta(days=6)
    txt = f"Semana del {lunes:%d/%m} al {dom:%d/%m/%Y}"
    if dom > fmax or lunes < fmin:
        txt += " (datos parciales)"
    return txt


def resumen_semana(df: pd.DataFrame, lunes, margen_manual: float = 30.0, dias_clavo: int = 90) -> dict:
    lunes = pd.Timestamp(lunes).normalize()
    domingo = lunes + pd.Timedelta(days=6)
    en_semana = (df["Fecha"] >= lunes) & (df["Fecha"] <= domingo)
    d = df[en_semana]
    dp = df[(df["Fecha"] >= lunes - pd.Timedelta(days=7)) & (df["Fecha"] < lunes)]

    k = calcular_kpis(d, margen_manual)
    kp = calcular_kpis(dp, margen_manual) if not dp.empty else None

    diario = (d.groupby("Fecha")["Importe"].sum()
              .reindex(pd.date_range(lunes, domingo), fill_value=0.0))

    agr = d.groupby("Producto", observed=True).agg(Importe=("Importe", "sum"),
                                                   Unidades=("Cantidad", "sum")).reset_index()
    agr["Producto"] = agr["Producto"].astype(str)
    top_prod = agr.nlargest(5, "Importe").reset_index(drop=True)
    top_prod["Participacion"] = top_prod["Importe"] / k["fact"] * 100 if k["fact"] else 0.0

    top_cat = (d.groupby("Categoria", observed=True)["Importe"].sum()
               .sort_values(ascending=False).head(5).reset_index())
    top_cat["Categoria"] = top_cat["Categoria"].astype(str)
    top_cat["Participacion"] = top_cat["Importe"] / k["fact"] * 100 if k["fact"] else 0.0

    # Alertas "a la fecha" del domingo de esa semana
    hasta = df[df["Fecha"] <= domingo]
    stock = None
    if {"Stock_Actual", "Stock_Minimo"} <= set(df.columns):
        snap = (hasta.sort_values("Fecha").groupby("Producto", observed=True).last()
                [["Stock_Actual", "Stock_Minimo"]].dropna().reset_index())
        snap["Producto"] = snap["Producto"].astype(str)
        sin = snap["Stock_Actual"] <= 0
        bajo = (snap["Stock_Actual"] < snap["Stock_Minimo"]) & ~sin
        crit = snap[sin | bajo].copy()
        crit["Faltante"] = (crit["Stock_Minimo"] - crit["Stock_Actual"]).clip(lower=0)
        stock = {"sin_stock": int(sin.sum()), "bajo": int(bajo.sum()),
                 "criticos": crit.sort_values("Faltante", ascending=False).head(5).reset_index(drop=True)}

    clavo = None
    if not hasta.empty:
        tabla, historial = productos_clavo(hasta, dias_clavo)
        if historial >= dias_clavo:
            cols = [c for c in ("Producto", "Dias_Sin_Venta", "Stock_Actual", "Capital_Inmovilizado")
                    if c in tabla.columns]
            top = tabla[cols].head(5).copy()
            top["Producto"] = top["Producto"].astype(str)
            clavo = {"n": len(tabla), "dias": dias_clavo, "top": top.reset_index(drop=True),
                     "capital": float(tabla["Capital_Inmovilizado"].sum())
                     if "Capital_Inmovilizado" in tabla.columns else None}

    # Texto "lo más destacado"
    destacados = []
    var = _pct_var(k["fact"], kp and kp["fact"])
    base = f"Facturaste {_ars(k['fact'])} en la semana"
    if var is None:
        destacados.append(base + ".")
    else:
        destacados.append(base + f", {abs(var):.1f}% {'más' if var >= 0 else 'menos'} que la semana anterior.")
    if diario.max() > 0:
        destacados.append(f"El mejor día fue el {DIAS_SEMANA[diario.idxmax().dayofweek].lower()} "
                          f"({_ars(diario.max())}).")
    if not top_prod.empty:
        destacados.append(f"El producto que más facturó fue {top_prod.loc[0, 'Producto']} "
                          f"({_ars(top_prod.loc[0, 'Importe'])}).")
    if stock and (stock["sin_stock"] or stock["bajo"]):
        destacados.append(f"Hay {_prod(stock['sin_stock'])} sin stock y {stock['bajo']} bajo el mínimo: "
                          "conviene armar el pedido a proveedores.")
    if clavo and clavo["n"]:
        extra = f", con {_ars(clavo['capital'])} de capital inmovilizado" if clavo["capital"] else ""
        destacados.append(f"Hay {clavo['n']} {'producto clavo' if clavo['n'] == 1 else 'productos clavo'} "
                          f"(sin ventas hace más de {clavo['dias']} días){extra}.")

    return {"lunes": lunes, "domingo": domingo, "kpis": k, "kpis_prev": kp, "diario": diario,
            "top_prod": top_prod, "top_cat": top_cat, "stock": stock, "clavo": clavo,
            "destacados": destacados, "dias_con_ventas": int((diario > 0).sum())}


# ----------------------------------------------------------------------------
# PDF
# ----------------------------------------------------------------------------
AZUL = colors.HexColor("#1F4E79")
GRIS = colors.HexColor("#5F6B7A")
VERDE = colors.HexColor("#1E7B4F")
ROJO = colors.HexColor("#B3261E")
CLARO = colors.HexColor("#EEF3F8")
ANCHO = A4[0] - 3.6 * cm

_ss = getSampleStyleSheet()
H1 = ParagraphStyle("H1", parent=_ss["Title"], fontName="Helvetica-Bold", fontSize=20,
                    textColor=AZUL, alignment=0, spaceAfter=2, leading=24)
SUB = ParagraphStyle("SUB", parent=_ss["Normal"], fontSize=10, textColor=GRIS, spaceAfter=8)
H2 = ParagraphStyle("H2", parent=_ss["Heading2"], fontName="Helvetica-Bold", fontSize=12.5,
                    textColor=AZUL, spaceBefore=12, spaceAfter=5)
TXT = ParagraphStyle("TXT", parent=_ss["Normal"], fontSize=9.5, leading=13.5)
BUL = ParagraphStyle("BUL", parent=TXT, leftIndent=12, bulletIndent=2, spaceAfter=2)
SMALL = ParagraphStyle("SMALL", parent=_ss["Normal"], fontSize=8, textColor=GRIS, leading=10)
KLAB = ParagraphStyle("KLAB", parent=SMALL, fontSize=8)
KVAL = ParagraphStyle("KVAL", parent=_ss["Normal"], fontName="Helvetica-Bold", fontSize=14.5, leading=18)
CELL = ParagraphStyle("CELL", parent=_ss["Normal"], fontSize=8.5, leading=10.5)


def _delta_par(actual, previo):
    var = _pct_var(actual, previo)
    if var is None:
        return Paragraph("sin semana anterior", SMALL)
    color = "#1E7B4F" if var >= 0 else "#B3261E"
    return Paragraph(f'<font color="{color}">{var:+.1f}% vs semana anterior</font>',
                     ParagraphStyle("D", parent=SMALL, fontSize=7.5))


def _tabla(encabezado, filas, anchos, alinear_der=()):
    data = [[Paragraph(f"<b>{escape(h)}</b>", ParagraphStyle("TH", parent=CELL, textColor=colors.white,
             alignment=2 if i in alinear_der else 0)) for i, h in enumerate(encabezado)]]
    for fila in filas:
        data.append([Paragraph(escape(str(v)), ParagraphStyle("TD", parent=CELL,
                     alignment=2 if i in alinear_der else 0)) for i, v in enumerate(fila)])
    t = Table(data, colWidths=anchos, repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), AZUL),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, CLARO]),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LINEBELOW", (0, -1), (-1, -1), 0.5, colors.HexColor("#C9D4E0")),
    ]))
    return t


def _grafico_diario(diario) -> Drawing:
    alto = 5.6 * cm
    dib = Drawing(ANCHO, alto)
    bc = VerticalBarChart()
    bc.x, bc.y = 52, 22
    bc.width, bc.height = ANCHO - 62, alto - 34
    bc.data = [[float(v) for v in diario.values]]
    bc.categoryAxis.categoryNames = DIAS_CORTO
    bc.categoryAxis.labels.fontName = bc.valueAxis.labels.fontName = "Helvetica"
    bc.categoryAxis.labels.fontSize = 8
    bc.valueAxis.labels.fontSize = 7.5
    bc.valueAxis.valueMin = 0
    bc.valueAxis.labelTextFormat = _corto
    bc.valueAxis.gridStrokeColor = colors.HexColor("#DDE3EA")
    bc.valueAxis.visibleGrid = True
    bc.bars[0].fillColor = AZUL
    bc.bars[0].strokeColor = None
    bc.barWidth = 18
    dib.add(bc)
    return dib


def _pie(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 7.5)
    canvas.setFillColor(GRIS)
    canvas.drawString(1.8 * cm, 1.1 * cm,
                      "Tablero Comercial PYME - Datos procesados solo durante la sesión; no se guardan en servidores.")
    canvas.drawRightString(A4[0] - 1.8 * cm, 1.1 * cm, f"Página {doc.page}")
    canvas.restoreState()


def generar_pdf(res: dict, negocio: str, rubro: str) -> bytes:
    k, kp = res["kpis"], res["kpis_prev"]
    story = [
        Paragraph("Reporte semanal", H1),
        Paragraph(f"{escape(negocio)} - {escape(rubro)}<br/>"
                  f"Semana del {res['lunes']:%d/%m/%Y} al {res['domingo']:%d/%m/%Y} "
                  f"- generado el {date.today():%d/%m/%Y}", SUB),
    ]

    # KPIs
    def celda(label, valor, actual, previo):
        return [Paragraph(label, KLAB), Paragraph(valor, KVAL), _delta_par(actual, previo)]

    kpis = Table([[
        celda("Facturación total", _ars(k["fact"]), k["fact"], kp and kp["fact"]),
        celda("Unidades vendidas", _num(k["unid"]), k["unid"], kp and kp["unid"]),
        celda(k["etq_ticket"], _ars(k["ticket"]), k["ticket"], kp and kp["ticket"]),
        celda(f"Ganancia estimada ({k['margen']:.0f}%)", _ars(k["gan"]), k["gan"], kp and kp["gan"]),
    ]], colWidths=[ANCHO / 4] * 4)
    kpis.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), CLARO),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#C9D4E0")),
        ("LINEAFTER", (0, 0), (-2, -1), 0.5, colors.white),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    story += [kpis, Spacer(1, 4)]

    # Destacados
    story.append(Paragraph("Lo más destacado", H2))
    for t in res["destacados"]:
        story.append(Paragraph(escape(t), BUL, bulletText="-"))

    # Gráfico diario
    story.append(Paragraph("Ventas por día", H2))
    if res["diario"].max() > 0:
        story.append(_grafico_diario(res["diario"]))
    else:
        story.append(Paragraph("No hubo ventas registradas en esta semana.", TXT))

    # Top productos y categorías
    if not res["top_prod"].empty:
        filas = [(i + 1, r.Producto, _num(r.Unidades), _ars(r.Importe), f"{r.Participacion:.1f}%")
                 for i, r in enumerate(res["top_prod"].itertuples())]
        story.append(KeepTogether([
            Paragraph("Los 5 productos que más facturaron", H2),
            _tabla(["#", "Producto", "Unidades", "Facturación", "% del total"], filas,
                   [0.9 * cm, ANCHO - 0.9 * cm - 8.4 * cm, 2.2 * cm, 3.4 * cm, 2.8 * cm], alinear_der=(2, 3, 4))]))
    if not res["top_cat"].empty:
        filas = [(r.Categoria, _ars(r.Importe), f"{r.Participacion:.1f}%") for r in res["top_cat"].itertuples()]
        story.append(KeepTogether([
            Paragraph("Facturación por categoría", H2),
            _tabla(["Categoría", "Facturación", "% del total"], filas,
                   [ANCHO - 6.4 * cm, 3.6 * cm, 2.8 * cm], alinear_der=(1, 2))]))

    # Stock
    st_ = res["stock"]
    if st_ is not None:
        bloque = [Paragraph("Alertas de stock", H2),
                  Paragraph(f"Sin stock: <b>{_prod(st_['sin_stock'])}</b> - "
                            f"Bajo el mínimo: <b>{_prod(st_['bajo'])}</b>.", TXT), Spacer(1, 4)]
        if not st_["criticos"].empty:
            filas = [(r.Producto, _num(r.Stock_Actual), _num(r.Stock_Minimo), _num(r.Faltante))
                     for r in st_["criticos"].itertuples()]
            bloque.append(_tabla(["Producto (los más urgentes)", "Stock", "Mínimo", "Falta"], filas,
                                 [ANCHO - 8.4 * cm, 2.2 * cm, 2.2 * cm, 4.0 * cm], alinear_der=(1, 2, 3)))
        story.append(KeepTogether(bloque))

    # Clavo
    cl = res["clavo"]
    if cl is not None and cl["n"]:
        txt = f"<b>{_prod(cl['n'])}</b> sin ventas hace más de {cl['dias']} días"
        if cl["capital"]:
            txt += f", con <b>{_ars(cl['capital'])}</b> de capital inmovilizado"
        bloque = [Paragraph("Productos clavo", H2), Paragraph(txt + ".", TXT), Spacer(1, 4)]
        enc = {"Producto": "Producto (los de más plata parada)", "Dias_Sin_Venta": "Días sin venta",
               "Stock_Actual": "Stock", "Capital_Inmovilizado": "Capital parado"}
        cols = list(cl["top"].columns)
        filas = []
        for r in cl["top"].itertuples(index=False):
            fila = []
            for c, v in zip(cols, r):
                fila.append(_ars(v) if c == "Capital_Inmovilizado" else (v if c == "Producto" else _num(v)))
            filas.append(fila)
        anchos = [ANCHO - 3.2 * cm * (len(cols) - 1)] + [3.2 * cm] * (len(cols) - 1)
        bloque.append(_tabla([enc[c] for c in cols], filas, anchos,
                             alinear_der=tuple(range(1, len(cols)))))
        story.append(KeepTogether(bloque))

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=1.8 * cm, rightMargin=1.8 * cm,
                            topMargin=1.6 * cm, bottomMargin=1.8 * cm,
                            title=f"Reporte semanal {res['lunes']:%d-%m-%Y} - {negocio}",
                            author="Tablero Comercial PYME")
    doc.build(story, onFirstPage=_pie, onLaterPages=_pie)
    return buf.getvalue()


def zip_reportes(reportes: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for clave in sorted(reportes):
            z.writestr(f"reporte_semanal_{clave}.pdf", reportes[clave]["pdf"])
    return buf.getvalue()


# ----------------------------------------------------------------------------
# Pestaña de Streamlit
# ----------------------------------------------------------------------------
def _delta_txt(actual, previo):
    var = _pct_var(actual, previo)
    return None if var is None else f"{var:+.1f}% vs semana anterior"


def _vista_previa(res: dict):
    import plotly.express as px

    k, kp = res["kpis"], res["kpis_prev"]
    c = st.columns(4)
    c[0].metric("Facturación", _ars(k["fact"]), _delta_txt(k["fact"], kp and kp["fact"]))
    c[1].metric("Unidades", _num(k["unid"]), _delta_txt(k["unid"], kp and kp["unid"]))
    c[2].metric(k["etq_ticket"], _ars(k["ticket"]), _delta_txt(k["ticket"], kp and kp["ticket"]))
    c[3].metric(f"Ganancia est. ({k['margen']:.0f}%)", _ars(k["gan"]), _delta_txt(k["gan"], kp and kp["gan"]))

    st.markdown("**Lo más destacado**")
    for t in res["destacados"]:
        st.markdown("- " + t.replace("$", "\\$"))        # evita que Streamlit lea $...$ como fórmula

    graf = pd.DataFrame({"Día": DIAS_SEMANA, "Facturación": res["diario"].values})
    fig = px.bar(graf, x="Día", y="Facturación", title="Ventas por día")
    fig.update_layout(separators=",.", yaxis_tickprefix="$ ", xaxis_title=None, yaxis_title=None,
                      margin=dict(l=10, r=10, t=50, b=10))
    st.plotly_chart(fig)

    col_a, col_b = st.columns(2)
    with col_a:
        st.markdown("**Top 5 productos**")
        t = res["top_prod"].copy()
        t["Importe"] = t["Importe"].map(_ars)
        t["Unidades"] = t["Unidades"].map(_num)
        t["Participacion"] = t["Participacion"].map(lambda v: f"{v:.1f}%")
        st.dataframe(t, hide_index=True)
    with col_b:
        if res["stock"] is not None and not res["stock"]["criticos"].empty:
            st.markdown("**Stock más urgente**")
            st.dataframe(res["stock"]["criticos"], hide_index=True)
        if res["clavo"] is not None and res["clavo"]["n"]:
            st.markdown("**Productos clavo (top 5)**")
            st.dataframe(res["clavo"]["top"], hide_index=True)


def ui_reportes(df: pd.DataFrame, negocio: str, rubro: str, data_id: str, margen_manual: float = 30.0):
    """
    df: datos COMPLETOS (sin filtrar por fecha ni categoría).
    data_id: identifica el conjunto de datos; si cambia, se borran los reportes de la sesión.
    """
    st.subheader("Reportes semanales")
    st.caption("Cada reporte cubre de lunes a domingo. Quedan guardados mientras dure tu sesión: "
               "descargalos para conservarlos (no se almacenan en ningún servidor).")

    if st.session_state.get("rep_data_id") != data_id:
        st.session_state["rep_data_id"] = data_id
        st.session_state["reportes"] = {}
        st.session_state.pop("rep_sel", None)
    reportes = st.session_state["reportes"]

    fmin, fmax = df["Fecha"].min(), df["Fecha"].max()
    semanas = semanas_disponibles(df)[:26]
    rotulos = {s: rotulo_semana(s, fmin, fmax) for s in semanas}
    completas = [i for i, s in enumerate(semanas) if s + timedelta(days=6) <= fmax and s >= fmin]
    sel = st.selectbox("Semana", semanas, index=completas[0] if completas else 0,
                       format_func=lambda s: rotulos[s])

    def generar(lunes):
        res = resumen_semana(df, lunes, margen_manual)
        clave = f"{lunes:%Y-%m-%d}"
        reportes[clave] = {"res": res, "pdf": generar_pdf(res, negocio, rubro), "rotulo": rotulos[lunes]}
        while len(reportes) > MAX_REPORTES:
            del reportes[min(reportes)]
        return clave

    b1, b2 = st.columns(2)
    if b1.button("📄 Generar reporte de esta semana", type="primary"):
        with st.spinner("Armando el reporte..."):
            st.session_state["rep_sel"] = generar(sel)
    if b2.button("🗂️ Generar las últimas 4 semanas"):
        with st.spinner("Armando los reportes..."):
            claves = [generar(s) for s in semanas[:4]]
        st.session_state["rep_sel"] = claves[0]

    if not reportes:
        st.info("Todavía no generaste ningún reporte. Elegí una semana y tocá el botón.")
        return

    st.divider()
    claves = sorted(reportes, reverse=True)
    if st.session_state.get("rep_sel") not in reportes:
        st.session_state["rep_sel"] = claves[0]
    elegido = st.selectbox("Reporte guardado en esta sesión", claves, key="rep_sel",
                           format_func=lambda c: reportes[c]["rotulo"])
    rep = reportes[elegido]

    d1, d2 = st.columns(2)
    d1.download_button("⬇️ Descargar este reporte (PDF)", rep["pdf"],
                       file_name=f"reporte_semanal_{elegido}.pdf", mime="application/pdf")
    if len(reportes) > 1:
        d2.download_button(f"⬇️ Descargar los {len(reportes)} reportes (ZIP)", zip_reportes(reportes),
                           file_name="reportes_semanales.zip", mime="application/zip")

    _vista_previa(rep["res"])

    with st.expander("Ver el PDF tal cual se descarga"):
        try:
            st.pdf(rep["pdf"])           # requiere streamlit[pdf]; si no está, se avisa abajo
        except Exception:
            st.caption("Este visor no está disponible en tu instalación. Descargá el PDF para abrirlo; "
                       "la vista previa de arriba muestra el mismo contenido.")
