"""
datos.py - Capa de datos de "Tablero Comercial PYME"

  - RUBROS: catálogo y etiquetas por rubro
  - generar_demo(): datos ficticios realistas (con inflación y productos clavo)
  - limpiar_datos(): limpia números/fechas en formato argentino y valida
  - plantilla_excel_bytes(): Excel modelo para descargar
"""
import io

import numpy as np
import pandas as pd

# ----------------------------------------------------------------------------
# Rubros: precios en pesos (referenciales, solo para la demo)
# ----------------------------------------------------------------------------
RUBROS = {
    "Indumentaria y Calzado": {
        "item": "Prenda", "items": "prendas", "tickets_dia": 8, "qty_max": 3,
        "catalogo": {
            "Remeras": [("Remera lisa algodón", 7000), ("Remera estampada", 8500),
                        ("Musculosa deportiva", 6000), ("Remera oversize", 9500)],
            "Pantalones": [("Jean clásico", 24000), ("Jogging algodón", 16000),
                           ("Bermuda gabardina", 13000), ("Pantalón cargo", 22000)],
            "Calzado": [("Zapatillas urbanas", 42000), ("Ojotas", 6500),
                        ("Zapatillas running", 55000), ("Botas de trabajo", 48000)],
        },
    },
    "Corralón y Ferretería": {
        "item": "Artículo", "items": "artículos", "tickets_dia": 10, "qty_max": 6,
        "catalogo": {
            "Construcción": [("Cemento 50kg", 9500), ("Cal hidratada 25kg", 5200),
                             ("Ladrillo hueco 12x18x33", 900), ("Hierro 8mm barra", 8500)],
            "Herramientas": [("Taladro percutor 650W", 62000), ("Amoladora 115mm", 48000),
                             ("Martillo carpintero", 7500), ("Juego destornilladores", 9800)],
            "Pinturas y sanitarios": [("Látex interior 20L", 78000), ("Esmalte sintético 4L", 32000),
                                      ("Rodillo + bandeja", 6500), ("Caño PVC 110mm", 14000)],
        },
    },
    "Almacén / Autoservicio": {
        "item": "Producto", "items": "productos", "tickets_dia": 35, "qty_max": 5,
        "catalogo": {
            "Almacén": [("Aceite girasol 900ml", 2100), ("Fideos tallarín 500g", 950),
                        ("Arroz largo fino 1kg", 1300), ("Azúcar 1kg", 1100)],
            "Bebidas": [("Gaseosa cola 2.25L", 2600), ("Agua mineral 2L", 1200),
                        ("Cerveza lata 473ml", 1500), ("Yerba mate 1kg", 4200)],
            "Limpieza y perfumería": [("Detergente 750ml", 1900), ("Lavandina 1L", 900),
                                      ("Papel higiénico x4", 2400), ("Shampoo 400ml", 3300)],
        },
    },
    "Repuestos / Automotor": {
        "item": "Repuesto", "items": "repuestos", "tickets_dia": 7, "qty_max": 2,
        "catalogo": {
            "Motor": [("Filtro de aceite", 5200), ("Bujías x4", 14000),
                      ("Correa de distribución kit", 68000), ("Aceite 10W40 4L", 34000)],
            "Frenos y suspensión": [("Pastillas de freno delanteras", 26000), ("Amortiguador delantero", 58000),
                                    ("Disco de freno", 42000), ("Rótula de dirección", 21000)],
            "Eléctrico": [("Batería 12V 65Ah", 115000), ("Lámpara H4 x2", 6800),
                          ("Burro de arranque", 98000), ("Escobillas limpiaparabrisas", 9200)],
        },
    },
}

def _n(x) -> str:
    """1234 -> '1.234' (solo el número, no el texto que lo rodea)."""
    return f"{int(x):,}".replace(",", ".")


COLUMNAS_PLANTILLA = ["Fecha", "Comprobante", "Producto", "Categoria", "Cantidad",
                      "Precio_Unitario", "Costo_Unitario", "Stock_Actual", "Stock_Minimo"]


# ----------------------------------------------------------------------------
# Datos de demostración
# ----------------------------------------------------------------------------
def generar_demo(rubro: str, dias: int = 180, seed: int = 7) -> pd.DataFrame:
    """Ventas ficticias: más movimiento viernes/sábado, inflación ~3% mensual,
    y 3 productos que dejan de venderse (para mostrar 'productos clavo')."""
    cfg = RUBROS[rubro]
    rng = np.random.default_rng(seed)

    prods = [(cat, nombre, costo) for cat, items in cfg["catalogo"].items() for nombre, costo in items]
    n = len(prods)

    pop = rng.dirichlet(np.full(n, 2.0))             # popularidad relativa
    clavo = np.argsort(pop)[:3]                      # los 3 menos vendidos se "mueren"
    p_antes = pop / pop.sum()
    p_despues = pop.copy()
    p_despues[clavo] = 0
    p_despues /= p_despues.sum()

    margen_cat = {cat: rng.uniform(0.30, 0.65) for cat in cfg["catalogo"]}
    stock_min = rng.integers(4, 15, n)
    stock_act = rng.integers(0, 35, n)
    stock_act[clavo] = rng.integers(20, 60, len(clavo))   # mercadería parada

    fin = pd.Timestamp.today().normalize()
    inicio = fin - pd.Timedelta(days=dias - 1)
    corte_clavo = fin - pd.Timedelta(days=int(rng.integers(100, 140)))
    peso_dia = [0.9, 0.9, 1.0, 1.0, 1.2, 1.5, 0.5]    # lunes..domingo

    filas, ticket = [], 1000
    for f in pd.date_range(inicio, fin):
        n_tickets = rng.poisson(cfg["tickets_dia"] * peso_dia[f.dayofweek])
        infl = 1.03 ** ((f - inicio).days / 30)
        p = p_antes if f < corte_clavo else p_despues
        for _ in range(n_tickets):
            ticket += 1
            for i in rng.choice(n, size=int(rng.integers(1, 4)), replace=False, p=p):
                cat, nombre, costo = prods[i]
                filas.append({
                    "Fecha": f,
                    "Comprobante": f"T-{ticket:06d}",
                    "Producto": nombre,
                    "Categoria": cat,
                    "Cantidad": int(rng.integers(1, cfg["qty_max"] + 1)),
                    "Precio_Unitario": round(costo * infl * (1 + margen_cat[cat]) / 10) * 10,
                    "Costo_Unitario": round(costo * infl / 10) * 10,
                    "Stock_Actual": int(stock_act[i]),
                    "Stock_Minimo": int(stock_min[i]),
                })
    return pd.DataFrame(filas, columns=COLUMNAS_PLANTILLA)


# ----------------------------------------------------------------------------
# Limpieza de formatos argentinos
# ----------------------------------------------------------------------------
def _a_numero(serie: pd.Series) -> pd.Series:
    """
    '$ 15.200,50' -> 15200.5 | '1.234.567' -> 1234567 | '(1.500,00)' -> -1500
    Si la columna ya es numérica (Excel real) no se toca.
    Regla para textos sin coma: un punto seguido de exactamente 3 dígitos
    ('15.200') se interpreta como separador de miles (convención argentina).
    """
    if pd.api.types.is_numeric_dtype(serie):
        return pd.to_numeric(serie, errors="coerce").astype("float64")

    s = serie.astype(str).str.strip()
    s = s.str.replace(r"[^\d,.\-()]", "", regex=True)          # saca $, espacios, letras
    negativo = s.str.startswith("(") & s.str.endswith(")")     # contabilidad: (1.500)
    s = s.str.replace(r"[()]", "", regex=True)

    con_coma = s.str.contains(",", regex=False)
    miles = ~con_coma & ((s.str.count(r"\.") > 1) | s.str.fullmatch(r"-?\d{1,3}\.\d{3}"))
    s_coma = s.str.replace(".", "", regex=False).str.replace(",", ".", regex=False)
    s_miles = s.str.replace(".", "", regex=False)

    limpio = pd.Series(np.where(con_coma, s_coma, np.where(miles, s_miles, s)), index=serie.index)
    out = pd.to_numeric(limpio, errors="coerce")
    return out.where(~negativo, -out.abs())


def _a_fecha(serie: pd.Series) -> pd.Series:
    """DD/MM/YYYY (o ISO, o número serial de Excel) -> fecha sin hora."""
    if pd.api.types.is_datetime64_any_dtype(serie):
        f = serie
    elif pd.api.types.is_numeric_dtype(serie):
        f = pd.to_datetime(serie, unit="D", origin="1899-12-30", errors="coerce")
    else:
        f = pd.to_datetime(serie.astype(str).str.strip(), dayfirst=True,
                           errors="coerce", format="mixed")
    if getattr(f.dt, "tz", None) is not None:
        f = f.dt.tz_localize(None)
    return f.dt.normalize()


def limpiar_datos(df: pd.DataFrame, importe_es_total: bool = False):
    """
    Recibe columnas con nombres estándar (después del mapeo).
    Devuelve (df_limpio, avisos). Lanza ValueError si los datos no sirven.
    """
    avisos = []
    df = df.copy()
    n0 = len(df)

    df["Fecha"] = _a_fecha(df["Fecha"])
    if df["Fecha"].isna().mean() > 0.5:
        raise ValueError("No pude interpretar la columna de fechas. Revisá que sea la correcta "
                         "y que tenga formato DD/MM/AAAA.")

    df["Cantidad"] = _a_numero(df["Cantidad"])
    df["Precio_Unitario"] = _a_numero(df["Precio_Unitario"])
    for c in ("Costo_Unitario", "Stock_Actual", "Stock_Minimo"):
        if c in df.columns:
            df[c] = _a_numero(df[c])

    df["Producto"] = df["Producto"].astype(str).str.strip()
    df.loc[df["Producto"].isin(["", "nan", "None", "NaN"]), "Producto"] = np.nan

    if "Categoria" in df.columns:
        cat = df["Categoria"].astype(str).str.strip()
        df["Categoria"] = cat.where(~cat.isin(["", "nan", "None", "NaN"]), "Sin categoría")
    else:
        df["Categoria"] = "Sin categoría"

    if "Comprobante" in df.columns:
        comp = df["Comprobante"].astype(str).str.strip()
        df["Comprobante"] = comp.where(~comp.isin(["", "nan", "None", "NaN"]), np.nan)

    obligatorias = ["Fecha", "Producto", "Cantidad", "Precio_Unitario"]
    antes = len(df)
    df = df.dropna(subset=obligatorias)
    if antes - len(df):
        avisos.append(f"Se descartaron {_n(antes - len(df))} filas con fecha, producto, cantidad o precio vacíos o ilegibles.")

    antes = len(df)
    df = df[df["Cantidad"] != 0]
    if antes - len(df):
        avisos.append(f"Se descartaron {_n(antes - len(df))} filas con cantidad 0.")

    if df.empty:
        raise ValueError("Después de limpiar no quedaron filas válidas. Revisá la vinculación de columnas.")

    if importe_es_total:
        df["Precio_Unitario"] = df["Precio_Unitario"] / df["Cantidad"]
        if "Costo_Unitario" in df.columns:
            avisos.append("Marcaste que el precio es el importe total: se dividió por la cantidad. "
                          "Revisá que el costo esté expresado por unidad.")

    devoluciones = int((df["Cantidad"] < 0).sum())
    if devoluciones:
        avisos.append(f"Hay {_n(devoluciones)} renglones con cantidad negativa (se toman como devoluciones y restan).")

    df["Importe"] = df["Cantidad"] * df["Precio_Unitario"]
    if "Costo_Unitario" in df.columns:
        df["Ganancia"] = (df["Precio_Unitario"] - df["Costo_Unitario"]) * df["Cantidad"]
        if df["Costo_Unitario"].isna().any():
            avisos.append("Algunos renglones no tienen costo: la ganancia se calcula solo con los que sí.")

    avisos.insert(0, f"Se analizaron {_n(len(df))} de {_n(n0)} filas.")
    return df.reset_index(drop=True), avisos


# ----------------------------------------------------------------------------
# Plantilla Excel
# ----------------------------------------------------------------------------
def plantilla_excel_bytes(rubro: str) -> bytes:
    ejemplo = generar_demo(rubro, dias=10).head(8).copy()
    ejemplo["Fecha"] = ejemplo["Fecha"].dt.date

    instrucciones = pd.DataFrame({
        "Columna": COLUMNAS_PLANTILLA,
        "Obligatoria": ["Sí", "No", "Sí", "No", "Sí", "Sí", "No", "No", "No"],
        "Qué poner": [
            "Fecha de la venta (DD/MM/AAAA)",
            "N° de ticket o factura. Permite calcular el ticket promedio real",
            "Nombre del producto",
            "Rubro o familia del producto",
            "Unidades vendidas",
            "Precio de venta por unidad",
            "Lo que te cuesta cada unidad (para calcular ganancia)",
            "Unidades en stock hoy",
            "Stock mínimo antes de reponer",
        ],
    })
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        ejemplo.to_excel(w, index=False, sheet_name="Ventas")
        instrucciones.to_excel(w, index=False, sheet_name="Instrucciones")
    return buf.getvalue()
