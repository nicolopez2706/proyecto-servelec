"""Reglas de codificacion de los instructivos I.FP02, probadas con codigos reales de Doc_Productos y del Listado."""
import pytest
from app import codificacion as c

VALIDOS = {
    "RIT4H2MA": "RC", "RIT4H2MA-0110": "RC", "RIM3D1BNA-0200": "RC", "RIM3C1CBMA": "RC",
    "RDT4J2MA-001": "RD", "RDM2F1MA": "RD",
    "SET4I1R3DBA": "SET", "SET4G1R3DCBAA": "SET",
    "BBEA100_92_AA": "BB", "BBEVX150_10_BA": "BB",
    "INMB310BA": "INV", "E6UINMB35AA": "EINV",
    "SER2M1G2AAA": "SER", "SERP4F1X0XAA": "SER",
    "EH851_0802BA0AA": "EH", "EH191_08BB0AA": "EH",
    "TAT100K001AA": "TRAFO", "ATM0K5002AA": "TRAFO", "TMC0K035001AA": "TRAFO", "TAT100K999AA": "TRAFO",
    "TRT11050AC": "TR_RC", "TRM1250AA": "TR_RC",
    "T056240150080B1": "NUCLEO", "M036180120060B1": "NUCLEO",
    "PYT170090E0AA": "PY", "PYM100050F1AA": "PY",
    "CH01M3040ABA": "CH", "CH0M47160AAA": "CH",
    "MCDS110V50AAA": "MCD", "MCDS110V40ASAC": "MCD",
    "MDA100APAA": "MDA", "MDA100ASFAA": "MDA", "MRC100ATTAA": "MRC",
}


@pytest.mark.parametrize("codigo,familia", VALIDOS.items())
def test_codigos_reales_validos(codigo, familia):
    r = c.leer(codigo)
    assert r["familia"] == familia and r["valido"], r["errores"]
    assert r["descripcion"]


def test_lectura_de_un_cargador_rc():
    r = c.leer(" rit4h2ma-0110 ")
    assert r["codigo"] == "RIT4H2MA-0110"
    assert r["descripcion"].startswith("Cargador RC inteligente trifásico 110 Vcc 50 A, cadena doble (CD), gabinete línea liviana")
    assert "Ethernet" in r["descripcion"] and "MPL" in r["descripcion"]
    assert r["modelo_comercial"] == "RCTI-110V-50A-CD-L"


def test_version_a_es_linea_pesada_y_m_liviana():
    assert "pesada" in c.leer("RIT4H2AA")["descripcion"]
    assert "liviana" in c.leer("RIT4H2MA")["descripcion"]
    assert c.leer("RDT4H2AA")["partes"]["version"] == "A"


@pytest.mark.parametrize("codigo,texto", [
    ("RIT4R2MA", "Corriente"),                 # R no esta en la tabla de corrientes
    ("RIT6H2MA", "Tensión"),                   # 6 no es una tension
    ("RIT4H5MA", "Cadenas"),
    ("RIT4F1MA-0500", "Comunicación"),         # 5 no es un protocolo (caso real de Doc_Productos)
    ("RDT4H2MA-008", "Opcionales"),
    ("BBVP190_10_AA", "Tipo de batería"),      # caso real: P no es una bateria
    ("EH751_08AA", "anterior"),                # codificacion hospitalaria obsoleta
    ("EH731D2_08AA", "anterior"),
    ("EH8510_08BA0AA", "formato"),
    ("EH151_0802BA0AA", "no aisladas"),        # no aisladas en un tipo que no las lleva
    ("EH851_08BA0AA", "tipo 8"),               # tipo 8 sin no aisladas
    ("TMH010KT001AA", "«T»"),                  # caso real
    ("TAT100K000AA", "001 a 999"),
    ("RIT4F2GAA", "formato"),                  # caso real con una letra de mas
    ("SET24-1000B", "formato"),
])
def test_codigos_con_errores(codigo, texto):
    r = c.leer(codigo)
    assert not r["valido"]
    assert any(texto in e for e in r["errores"]), r["errores"]


def test_avisos_de_uso_real():
    assert any("CB" in a for a in c.leer("RIM3C1CBMA")["avisos"])
    assert any("«_»" in a for a in c.leer("RIT4H2MA_0110")["avisos"])
    assert any("ceros adelante" in a for a in c.leer("TAT003K002AA")["avisos"])
    assert any("no está en el instructivo" in a for a in c.leer("TMS0K15003AA")["avisos"])
    assert any("redundancia" in a for a in c.leer("SET4I1R2DAA")["avisos"])  # 2 x 20 A no da 60 A
    assert any("µH" in a for a in c.leer("CH270U120AA")["errores"] + c.leer("CH270U120AA")["avisos"]) or not c.leer("CH270U120AA")["valido"]


def test_familias_sin_instructivo_no_se_validan_pero_se_reconocen():
    for codigo in ("GAB100AA", "DIS206AA", "PMT_CSVAA", "RGI1K12AA"):
        r = c.leer(codigo)
        assert r["familia"] is None and not r["valido"] and not r["errores"]
        assert "sin instructivo" in r["avisos"][0]
    assert "No coincide" in c.leer("XYZ123")["avisos"][0]
    assert c.leer("")["errores"] == ["Código vacío."]


def test_generar_codigos():
    assert c.generar("RC", {"modelo": "RIT", "tension": "4", "corriente": "H", "cadenas": "2", "version": "M"})["codigo"] == "RIT4H2MA"
    assert c.generar("RC", {"modelo": "RIT", "tension": "4", "corriente": "H", "cadenas": "2", "version": "M", "com": "1", "mpl": "1"})["codigo"] == "RIT4H2MA-0110"
    assert c.generar("RD", {"modelo": "RDT", "tension": "4", "corriente": "J", "cadenas": "2", "version": "M", "opcionales": "1"})["codigo"] == "RDT4J2MA-001"
    assert c.generar("BB", {"tipo": "E", "bateria": "A", "ah": "100", "cantidad": "92", "version": "A"})["codigo"] == "BBEA100_92_AA"
    assert c.generar("EH", {"tipo": "8", "potencia": "5", "monitor": "1", "aisladas": 8, "no_aisladas": 2, "elec": "B",
                            "mec": "A", "dlf": "0", "version": "A"})["codigo"] == "EH851_0802BA0AA"
    assert c.generar("NUCLEO", {"fases": "T", "seccion": 56, "ventana": 240, "entrecentro": 150, "apilado": 80,
                                "fesi": "B", "posiciones": 1})["codigo"] == "T056240150080B1"
    assert c.generar("TRAFO", {"modelo": "TAT", "potencia": "100K", "crono": 1, "version": "A"})["codigo"] == "TAT100K001AA"
    r = c.generar("RC", {"modelo": "RIT", "tension": "7", "corriente": "H", "cadenas": "2", "version": "M"})
    assert not r["valido"]
    with pytest.raises(ValueError, match="Corriente"):
        c.generar("RC", {"modelo": "RIT", "tension": "4", "cadenas": "2", "version": "M"})
    with pytest.raises(ValueError, match="desconocida"):
        c.generar("NADA", {})


def test_siguiente_cronologico():
    existentes = ["TAT100K001AA", "TAT100K004BA", "TAT100K999AA", "TAM3K002AA", "TAM003K007AA", "TAM3K5001AA"]
    assert c.siguiente_cronologico("TAT", "100K", existentes) == "005"   # el 999 (generico) no cuenta
    assert c.siguiente_cronologico("TAM", "3K", existentes) == "008"     # 3K y 003K son la misma potencia
    assert c.siguiente_cronologico("TAM", "3K5", existentes) == "002"
    assert c.siguiente_cronologico("ATT", "20K", existentes) == "001"


def test_familias_para_pantallas():
    f = {x["id"]: x for x in c.familias()}
    assert set(f) >= {"RC", "RD", "SET", "BB", "INV", "EINV", "SER", "EH", "TRAFO", "NUCLEO", "PY", "CH", "MCD", "MDA", "MRC", "TR_RC"}
    tension = next(p for p in f["RC"]["partes"] if p["clave"] == "tension")
    assert tension["opciones"]["4"] == "110 Vcc"
