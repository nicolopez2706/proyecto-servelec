"""Reglas de codificacion de productos SERVELEC (instructivos I.FP02 de Ingenieria de Producto).

Tres funciones para el resto del portal:
    leer(codigo)               -> dice a que familia pertenece, si cumple la regla y que significa cada parte.
    generar(familia, valores)  -> arma un codigo a partir de sus caracteristicas (y lo valida).
    siguiente_cronologico(...) -> proximo N.º cronologico libre de un transformador (001-998; 999 = generico).

Las tablas estan arriba de todo para que Ingenieria pueda corregirlas sin tocar la logica.
Fuente de cada regla: I.FP02.01.E (RC), .02.A (modulos RC), .03.C (RD), .05.G (bancos), .06.A (SET),
.07.A (inversores), .08.B (transformadores, nucleos, prensayugos), .09.B (SER), .10.C (hospitalarios).
Lo que el instructivo no dice pero se usa en Doc_Productos esta marcado como "uso real" y produce un aviso, no un error.
"""
import re

# ---------------------------------------------------------------- tablas comunes
TENSION_CC = {"1": "12 Vcc", "2": "24 Vcc", "3": "48 Vcc", "4": "110 Vcc", "5": "220 Vcc",
              "8": "algunas tensiones", "9": "todas las tensiones"}
TENSION_CC_CORTA = {"1": "12V", "2": "24V", "3": "48V", "4": "110V", "5": "220V"}
CORRIENTE = {"A": 5, "B": 10, "C": 15, "D": 20, "E": 25, "F": 30, "G": 40, "H": 50, "I": 60, "J": 70,
             "K": 80, "L": 90, "M": 100, "N": 150, "O": 200, "P": 250, "Q": 300}
CORRIENTE_TXT = {k: f"{v} A" for k, v in CORRIENTE.items()} | {"Z": "todas las corrientes"}
CADENAS = {"0": "sin cadena de diodos (SC)", "1": "cadena simple (CS)", "2": "cadena doble (CD)", "9": "todas"}
CADENAS_SET = CADENAS | {"3": "cadena triple (CT)"}
CADENAS_CORTO = {"0": "SC", "1": "CS", "2": "CD", "3": "CT"}
GRADO_IP = {"0": "IP21", "1": "IP41", "2": "IP23", "3": "IP43", "4": "IP53"}

# ---------------------------------------------------------------- cargadores RC (I.FP02.01.E)
MODELO_RC = {"RIT": "cargador RC inteligente trifásico", "RAT": "cargador RC analógico trifásico",
             "RIM": "cargador RC inteligente monofásico", "RAM": "cargador RC analógico monofásico"}
NOMBRE_COMERCIAL = {"RIT": "RCTI", "RIM": "RCMI", "RAM": "RCMA", "RDT": "RDT", "RDM": "RDM"}  # el de RAT no figura
COMUNICACION_RC = {"0": "RS485 Modbus RTU", "1": "Ethernet TCP/IP", "2": "SNMP", "3": "DNP3", "4": "IEC 61850", "X": "no aplica"}
MPL = {"0": "sin MPL", "1": "con MPL (monitor de parámetros de línea)"}
ALARMAS_RC = {"0": "alarmas estándar", "1": "con TERO (anunciador de alarmas)", "2": "con alarma de interruptor abierto"}

# ---------------------------------------------------------------- cargadores RD (I.FP02.03.C)
MODELO_RD = {"RDT": "cargador RD digital trifásico", "RDM": "cargador RD digital monofásico"}
COMUNICACION_RD = {"0": "Modbus RTU RS485 + Modbus TCP/IP", "1": "DNP3", "2": "SNMP", "3": "PROFIBUS", "4": "IEC 61850", "X": "no aplica"}
OPCIONALES_RD = {"0": "sin opcionales", "1": "con LVD", "2": "con señalización de interruptores", "3": "con termostato",
                 "4": "con señalización + termostato", "5": "con LVD + señalización", "6": "con LVD + termostato",
                 "7": "con LVD + señalización + termostato"}

# ---------------------------------------------------------------- bancos de baterias (I.FP02.05.G)
TIPO_BANCO = {"E": "escalonado", "G": "con gabinete", "P": "plano", "V": "vertical", "EV": "escalonado vertical", "Z": "todos los tipos"}
TIPO_BATERIA = {"A": "KPL", "B": "KPM", "C": "KPH", "D": "CS", "E": "CFP", "F": "6FM", "G": "CRE", "H": "LFPV", "I": "GNL",
                "J": "CFPV", "K": "LP", "L": "SBM (Saft Nife)", "M": "GNM", "N": "KBG", "O": "KBL",
                "X": "todas Ni-Cd", "Y": "todas Pb-Ca"}

# ---------------------------------------------------------------- inversores (I.FP02.07.A)
MODELO_INV = {"INM": "inversor monofásico", "INT": "inversor trifásico"}
SALIDA_CA = {"A": "110 Vca", "B": "220 Vca", "C": "380 Vca", "Z": "todas las tensiones de salida"}
VERSION_INV = {"A": "Ethernet TCP/IP", "B": "RS485 Modbus RTU", "C": "SNMP"}
RACK = {"4": "4 unidades de rack", "6": "6 unidades de rack", "8": "8 unidades de rack"}

# ---------------------------------------------------------------- SER / SERP (I.FP02.09.B)
CORRIENTE_CADENA_SER = CORRIENTE_TXT | {"X": "0 A (sin cadena)"}
TENSION_INV_SER = {"0": "sin inversor", "1": "110 Vca", "2": "220 Vca", "3": "380 Vca", "4": "todas"}
POTENCIA_INV_SER = {chr(ord("A") + i): f"{i + 1} kVA" for i in range(10)} | {"X": "sin inversor"}

# ---------------------------------------------------------------- hospitalarios (I.FP02.10.C)
TIPO_EH = {"1": "VITA", "2": "MODULAR", "3": "tablero de conmutación", "4": "VITA con salidas no aisladas",
           "5": "transformador en gabinete separado", "6": "tablero de conmutación + transformador separado",
           "7": "VITA nuevo", "8": "VITA con salidas no aisladas"}
POTENCIA_EH = {"3": "3 kVA", "5": "5 kVA", "8": "8 kVA", "9": "todas las potencias"}
MONITOR_EH = {"1": "Vita Guard", "2": "Contrel", "3": "Bender"}
OPC_ELECTRICO_EH = {"A": "sin llave de rodeo de UPS", "B": "con llave de rodeo de UPS", "C": "con relé diferencial (MCR-ABB)"}
OPC_MECANICO_EH = {"A": "con techo ventilado", "B": "sin techo ventilado", "C": "gabinete más grande"}

# ---------------------------------------------------------------- transformadores y componentes (I.FP02.08.B)
MODELO_TRAFO = {
    "ATM": "autotransformador monofásico", "ATT": "autotransformador trifásico", "ATA": "autotransformador de arranque",
    "ATP": "autotransformador con tapas", "TAT": "transformador seco de aislación trifásico",
    "TAM": "transformador seco de aislación monofásico", "TOR": "transformador toroidal",
    "TMP": "transformador de mando y potencia", "TMM": "transformador de mando multitensión",
    "TMH": "transformador para máquina herramienta", "TH": "transformador hospitalario",
    "TMV": "transformador de medición de tensión", "RI": "reactancia interfase RG", "BOB": "bobina", "I": "inductor",
    "TBET": "transformador Betonmac", "TBIS": "transformador Bisignano", "TBOG": "transformador Bogamac",
    "TCOR": "transformador Cormedic", "TENV": "transformador Envamec", "TFPK": "transformador Fripack",
    "TTPS": "transformador TP Sistemas", "THER": "transformador Herran", "TBOH": "transformador Boherdi",
    "TEC": "transformador Energía Confiable", "TMAI": "transformador IMA MAI", "TINS": "transformador Instrelec",
}
# Familias con carpeta en Doc_Productos\TRANSFORMADORES que el instructivo no nombra (uso real).
MODELO_TRAFO_USO_REAL = {
    "TMS": "transformador de mando simple tensión", "TMC": "transformador de mando para contactores",
    "TME": "transformador monofásico económico", "TAV": "transformador adaptador de voltaje trifásico",
    "AMH": "autotransformador para máquina herramienta", "TDS": "transformador de sincronismo",
    "TPP": "transformador con pines", "TMSRD": "transformador de mando para riel DIN", "TIC": "transformador inyector de corriente",
}
FE_SI = {"A": "G.O. SL perforado", "B": "G.O. 45° sin perforación", "C": "G.O. 90° sin perforación",
         "D": "G.N.O. 90° sin perforación", "E": "G.O. SL sin perforación", "F": "G.O. 45° perforado",
         "G": "G.O. 90° perforado", "H": "G.N.O. 90° perforado"}
FASES = {"M": "monofásico", "T": "trifásico"}
TENSORES = {"E": "con tensores", "F": "sin tensores"}
ORIFICIOS = {"0": "sin orificios", "1": "con orificios"}

# ---------------------------------------------------------------- modulos de cargadores RC (I.FP02.02.A)
TIPO_MRC = {"ST": "semicontrolado trifásico", "TT": "totalmente controlado trifásico",
            "SM": "semicontrolado monofásico", "TM": "totalmente controlado monofásico"}
TIPO_MCD = {"S": "cadena simple", "D": "cadena doble", "T": "cadena triple"}
EMPLAZAMIENTO_MDA = {"SF": "semifondo", "P": "piso"}
TENSIONES_TR = ("110", "220", "12", "24", "48", "125")       # orden importa: 12 antes que 125

# Prefijos que existen en Doc_Productos pero no tienen instructivo (solo se informan).
SIN_INSTRUCTIVO = [
    (r"^SER[A-OQ-Z]", "serigrafía (prefijo SER igual al de los Sistemas de Energía de Reserva)"),
    (r"^GAB", "gabinete"), (r"^G[MT]\d", "gabinete de transformador"), (r"^DIS\d", "disipador"),
    (r"^BAR", "barra colectora"), (r"^MCF", "módulo MCF"), (r"^MRP", "módulo MRP"), (r"^PMT?_", "placa electrónica"),
    (r"^RG(I|C|SC|M)", "rectificador de electrólisis (RG)"), (r"^TRE\d", "transformador de rectificador RG"),
    (r"^RCC|^FNC|^RPC", "cargador/fuente sin instructivo"), (r"^BP\d", "battery pack"), (r"^FAE", "FAECB"),
    (r"^MLA|^KITMLA|^DLF", "monitor Vita Guard y accesorios"), (r"^SERV\.?TEC", "servicio de post-venta"),
    (r"^[A-Z]{3}REP\d", "lote de repuestos"),
]


# ================================================================ definicion de familias
def _f(id, nombre, instructivo, detecta, patron, campos, formato, armar=None, extra=None):
    return {"id": id, "nombre": nombre, "instructivo": instructivo, "detecta": re.compile(detecta),
            "patron": re.compile(patron), "campos": campos, "formato": formato, "armar": armar, "extra": extra}


def _campo(nombre, tabla=None, tipo=None):
    return {"nombre": nombre, "tabla": tabla, "tipo": tipo}


VR = r"(?P<version>[A-Z])(?P<revision>[A-Z])"


def _extra_rc(g, av, er):
    if g.get("bat") == "CB":
        av.append("Usa «CB» para «con baterías»; el instructivo dice «B».")
    if g.get("sep") == "_":
        av.append("El sufijo va separado con «_»; el instructivo usa «-».")
    if g["modelo"] in ("RAT", "RAM") and g.get("com") not in (None, "X", "0"):
        av.append("Cargador analógico con comunicación cargada: el instructivo prevé X (no aplica). Revisar.")


def _extra_rd(g, av, er):
    if g.get("sep") == "_":
        av.append("El sufijo va separado con «_»; el instructivo usa «-».")


def _extra_set(g, av, er):
    if g.get("bat"):
        av.append("Lleva «CB» (con baterías): se usa en Doc_Productos pero el instructivo SET no lo define.")
    try:
        total, mod = CORRIENTE[g["corriente"]], CORRIENTE[g["corriente_modulo"]] * int(g["modulos"])
        if mod != total:
            av.append(f"La corriente del equipo ({total} A) no es igual a módulos × corriente por módulo ({mod} A). Puede ser redundancia: revisar.")
    except (KeyError, ValueError):
        pass


def _extra_eh(g, av, er):
    if g.get("no_aisladas") and g["tipo"] not in ("4", "8"):
        er.append("Las salidas no aisladas solo van en los tipos con salidas no aisladas (4 y 8).")
    if g["tipo"] == "8" and not g.get("no_aisladas"):
        er.append("El tipo 8 lleva la cantidad de salidas no aisladas (2 dígitos más).")
    if g.get("no_aisladas") and g["tipo"] == "4":
        av.append("El instructivo dice que las no aisladas aplican solo al tipo 8; en la práctica también se usa el 4.")


def _extra_trafo(g, av, er):
    if g["modelo"] in MODELO_TRAFO_USO_REAL:
        av.append(f"La familia {g['modelo']} existe en Doc_Productos pero no está en el instructivo I.FP02.08.B.")
    if g["crono"] == "000":
        er.append("El N.º cronológico va de 001 a 999.")
    if g["crono"] == "999":
        av.append("Cronológico 999 = código genérico.")
    if re.match(r"^0\d", g["potencia"]):
        av.append(f"Potencia escrita con ceros adelante («{g['potencia']}»); el instructivo la escribe sin ceros "
                  f"(ej. 3K, 0K5). Con las dos formas el mismo modelo y potencia puede quedar con dos numeraciones.")


def _extra_mcd(g, av, er):
    if g.get("especial"):
        av.append("Lleva «S» después de la corriente (cadena especial): se usa en Doc_Productos pero el instructivo no lo define.")


def _extra_ch(g, av, er):
    ind = g["inductancia"]
    if len(ind) != 4:
        er.append(f"La inductancia debe ocupar 4 caracteres con la coma marcada con M (mH) o U (µH); tiene {len(ind)} («{ind}»).")
    if "U" in ind:
        av.append("Usa U (µH) para la inductancia: el instructivo solo prevé M (mH).")


def _extra_mrc(g, av, er):
    av.append("La corriente va en amperes (uso real); la tabla del instructivo I.FP02.02.A usa letras.")


def _potencia_kva(p):
    ent, _, dec = p.partition("K")
    return float(f"{int(ent)}.{dec or '0'}")


def _inductancia(v):
    u = "µH" if "U" in v else "mH"
    num = v.replace("M", ".").replace("U", ".")
    try:
        x = float(num.strip(".") if num.endswith(".") or num.startswith(".") else num)
    except ValueError:
        return v
    return f"{x:g} {u}".replace(".", ",")


FAMILIAS = [
    _f("RC", "Cargadores RC", "I.FP02.01.E", r"^(RIT|RAT|RIM|RAM)\d",
       r"^(?P<modelo>RIT|RAT|RIM|RAM)(?P<tension>\d)(?P<corriente>[A-Z])(?P<cadenas>\d)(?P<bat>CB|B)?" + VR +
       r"(?:(?P<sep>[-_])(?P<ip>\d)(?P<com>[\dX])(?P<mpl>\d)(?P<alarmas>\d))?$",
       {"modelo": _campo("Modelo", MODELO_RC), "tension": _campo("Tensión de salida", TENSION_CC),
        "corriente": _campo("Corriente de salida", CORRIENTE_TXT), "cadenas": _campo("Cadenas de diodos", CADENAS),
        "bat": _campo("Baterías", {"B": "con baterías dentro del gabinete", "CB": "con baterías dentro del gabinete"}),
        "version": _campo("Versión", tipo="version_gabinete"), "revision": _campo("Revisión", tipo="letra"),
        "ip": _campo("Grado IP", GRADO_IP), "com": _campo("Comunicación", COMUNICACION_RC), "mpl": _campo("MPL", MPL),
        "alarmas": _campo("Alarmas", ALARMAS_RC)},
       "XXX Φ X Φ [B] X X [-ΦΦΦΦ]  (modelo, tensión, corriente, cadenas, [baterías], versión, revisión, [-IP, comunicación, MPL, alarmas])",
       armar=lambda v: f"{v['modelo']}{v['tension']}{v['corriente']}{v['cadenas']}{v.get('bat', '')}{v['version']}{v['revision']}"
                       + (f"-{v.get('ip', '0')}{v.get('com', '0')}{v.get('mpl', '0')}{v.get('alarmas', '0')}"
                          if any(v.get(k, "0") != "0" for k in ("ip", "com", "mpl", "alarmas")) else ""),
       extra=_extra_rc),
    _f("RD", "Cargadores RD", "I.FP02.03.C", r"^(RDT|RDM)\d",
       r"^(?P<modelo>RDT|RDM)(?P<tension>\d)(?P<corriente>[A-Z])(?P<cadenas>\d)" + VR +
       r"(?:(?P<sep>[-_])(?P<ip>\d)(?P<com>[\dX])(?P<opcionales>\d))?$",
       {"modelo": _campo("Modelo", MODELO_RD), "tension": _campo("Tensión de salida", TENSION_CC),
        "corriente": _campo("Corriente de salida", CORRIENTE_TXT), "cadenas": _campo("Cadenas de diodos", CADENAS),
        "version": _campo("Versión", tipo="version_gabinete"), "revision": _campo("Revisión", tipo="letra"),
        "ip": _campo("Grado IP", GRADO_IP), "com": _campo("Comunicación", COMUNICACION_RD),
        "opcionales": _campo("Opcionales", OPCIONALES_RD)},
       "XXX Φ X Φ X X [-ΦΦΦ]  (modelo, tensión, corriente, cadenas, versión, revisión, [-IP, comunicación, opcionales])",
       armar=lambda v: f"{v['modelo']}{v['tension']}{v['corriente']}{v['cadenas']}{v['version']}{v['revision']}"
                       + (f"-{v.get('ip', '0')}{v.get('com', '0')}{v.get('opcionales', '0')}"
                          if any(v.get(k, "0") != "0" for k in ("ip", "com", "opcionales")) else ""),
       extra=_extra_rd),
    _f("SET", "Cargadores SET", "I.FP02.06.A", r"^SET\d",
       r"^SET(?P<tension>\d)(?P<corriente>[A-Z])(?P<cadenas>\d)R(?P<modulos>\d)(?P<corriente_modulo>[A-Z])(?P<bat>CB)?" + VR + "$",
       {"tension": _campo("Tensión", TENSION_CC), "corriente": _campo("Corriente del equipo", CORRIENTE_TXT),
        "cadenas": _campo("Cadenas de diodos", CADENAS_SET), "modulos": _campo("N.º de módulos rectificadores", tipo="numero"),
        "corriente_modulo": _campo("Corriente por módulo", CORRIENTE_TXT), "bat": _campo("Baterías", {"CB": "con baterías"}),
        "version": _campo("Versión", tipo="letra"), "revision": _campo("Revisión", tipo="letra")},
       "SET Φ X Φ R Φ X X X  (tensión, corriente, cadenas, R + módulos, corriente por módulo, versión, revisión)",
       armar=lambda v: f"SET{v['tension']}{v['corriente']}{v['cadenas']}R{v['modulos']}{v['corriente_modulo']}{v.get('bat', '')}{v['version']}{v['revision']}",
       extra=_extra_set),
    _f("BB", "Bancos de baterías", "I.FP02.05.G", r"^BB(EV|[EGPVZ])[A-Z]\d",
       r"^BB(?P<tipo>EV|E|G|P|V|Z)(?P<bateria>[A-Z])(?P<ah>\d{1,3})_(?P<cantidad>\d{1,3})_" + VR + "$",
       {"tipo": _campo("Tipo de banco", TIPO_BANCO), "bateria": _campo("Tipo de batería", TIPO_BATERIA),
        "ah": _campo("Capacidad por batería (Ah)", tipo="numero"), "cantidad": _campo("Cantidad de baterías", tipo="numero"),
        "version": _campo("Versión", {"A": "estándar", "B": "con bandeja antiderrame"}, tipo="letra"),
        "revision": _campo("Revisión", tipo="letra")},
       "BB X X ΦΦΦ _ ΦΦΦ _ X X  (tipo de banco, batería, Ah, cantidad, versión, revisión)",
       armar=lambda v: f"BB{v['tipo']}{v['bateria']}{int(v['ah'])}_{int(v['cantidad'])}_{v['version']}{v['revision']}"),
    _f("EINV", "Equipos inversores (rack 19\")", "I.FP02.07.A", r"^E\dU(INM|INT)",
       r"^E(?P<rack>\d)U(?P<modelo>INM|INT)(?P<salida>[A-Z])(?P<entrada>\d)(?P<potencia>10|[1-9])" + VR + "$",
       {"rack": _campo("Gabinete", RACK), "modelo": _campo("Modelo", MODELO_INV), "salida": _campo("Tensión de salida", SALIDA_CA),
        "entrada": _campo("Tensión de entrada", TENSION_CC), "potencia": _campo("Potencia (kVA)", tipo="numero"),
        "version": _campo("Versión (comunicación)", VERSION_INV, tipo="letra"), "revision": _campo("Revisión", tipo="letra")},
       "E Φ U + código de inversor",
       armar=lambda v: f"E{v['rack']}U{v['modelo']}{v['salida']}{v['entrada']}{int(v['potencia'])}{v['version']}{v['revision']}"),
    _f("INV", "Inversores CC-CA", "I.FP02.07.A", r"^(INM|INT)[A-Z]\d",
       r"^(?P<modelo>INM|INT)(?P<salida>[A-Z])(?P<entrada>\d)(?P<potencia>10|[1-9])" + VR + "$",
       {"modelo": _campo("Modelo", MODELO_INV), "salida": _campo("Tensión de salida", SALIDA_CA),
        "entrada": _campo("Tensión de entrada", TENSION_CC), "potencia": _campo("Potencia (kVA)", tipo="numero"),
        "version": _campo("Versión (comunicación)", VERSION_INV, tipo="letra"), "revision": _campo("Revisión", tipo="letra")},
       "XXX X Φ Φ[Φ] X X  (modelo, salida CA, entrada CC, potencia 1-10 kVA, versión = comunicación, revisión)",
       armar=lambda v: f"{v['modelo']}{v['salida']}{v['entrada']}{int(v['potencia'])}{v['version']}{v['revision']}"),
    _f("SER", "Sistemas de Energía de Reserva (SER / SERP)", "I.FP02.09.B", r"^SERP?\d",
       r"^(?P<modelo>SERP|SER)(?P<tension>\d)(?P<corriente>[A-Z])(?P<cadenas>\d)(?P<corriente_cadena>[A-Z])"
       r"(?P<tension_inv>\d)(?P<potencia_inv>[A-Z])(?P<version>[A-Z0-9])(?P<revision>[A-Z])$",
       {"modelo": _campo("Tipo", {"SER": "sistema de energía de reserva", "SERP": "sistema de energía de reserva portátil"}),
        "tension": _campo("Tensión del SET", TENSION_CC), "corriente": _campo("Corriente del SET", CORRIENTE_TXT),
        "cadenas": _campo("Cadenas", CADENAS_SET), "corriente_cadena": _campo("Corriente de cadenas", CORRIENTE_CADENA_SER),
        "tension_inv": _campo("Tensión de salida del inversor", TENSION_INV_SER),
        "potencia_inv": _campo("Potencia del inversor", POTENCIA_INV_SER),
        "version": _campo("Versión", tipo="letra_o_numero"), "revision": _campo("Revisión", tipo="letra")},
       "SER[P] Φ X Φ X Φ X X X  (tensión SET, corriente SET, cadenas, corriente de cadenas, tensión inversor, potencia inversor, versión, revisión)",
       armar=lambda v: f"{v.get('modelo', 'SER')}{v['tension']}{v['corriente']}{v['cadenas']}{v['corriente_cadena']}{v['tension_inv']}{v['potencia_inv']}{v['version']}{v['revision']}"),
    _f("EH", "Equipos hospitalarios", "I.FP02.10.C", r"^EH\d",
       r"^EH(?P<tipo>\d)(?P<potencia>\d)(?P<monitor>\d)_(?P<aisladas>\d{2})(?P<no_aisladas>\d{2})?"
       r"(?P<elec>[A-Z])(?P<mec>[A-Z])(?P<dlf>\d)" + VR + "$",
       {"tipo": _campo("Tipo de equipo", TIPO_EH), "potencia": _campo("Potencia", POTENCIA_EH), "monitor": _campo("Monitor", MONITOR_EH),
        "aisladas": _campo("Térmicas aisladas", tipo="numero"), "no_aisladas": _campo("Térmicas no aisladas", tipo="numero"),
        "elec": _campo("Opcional eléctrico", OPC_ELECTRICO_EH), "mec": _campo("Opcional mecánico", OPC_MECANICO_EH),
        "dlf": _campo("Cantidad de DLF", {"0": "sin DLF", "1": "1 DLF", "2": "2 DLF", "3": "3 DLF"}),
        "version": _campo("Versión", tipo="letra"), "revision": _campo("Revisión", tipo="letra")},
       "EH Φ Φ Φ _ ΦΦ [ΦΦ] X X Φ X X  (tipo, potencia, monitor, _, aisladas, [no aisladas], opc. eléctrico, opc. mecánico, DLF, versión, revisión)",
       armar=lambda v: f"EH{v['tipo']}{v['potencia']}{v['monitor']}_{int(v['aisladas']):02d}"
                       + (f"{int(v['no_aisladas']):02d}" if v.get("no_aisladas") not in (None, "") else "")
                       + f"{v['elec']}{v['mec']}{v['dlf']}{v['version']}{v['revision']}",
       extra=_extra_eh),
    _f("TR_RC", "Transformadores rectificadores de cargadores RC (TRT/TRM)", "I.FP02.02.A", r"^(TRT|TRM)\d",
       r"^(?P<modelo>TRT|TRM)(?P<tension>" + "|".join(TENSIONES_TR) + r")(?P<corriente>\d{1,3})" + VR + "$",
       {"modelo": _campo("Modelo", {"TRT": "transformador rectificador trifásico", "TRM": "transformador rectificador monofásico"}),
        "tension": _campo("Tensión del cargador (V)", tipo="numero"), "corriente": _campo("Corriente del cargador (A)", tipo="numero"),
        "version": _campo("Versión", tipo="letra"), "revision": _campo("Revisión", tipo="letra")},
       "TRT/TRM + tensión (V) + corriente (A) + versión + revisión",
       armar=lambda v: f"{v['modelo']}{int(v['tension'])}{int(v['corriente'])}{v['version']}{v['revision']}"),
    _f("TRAFO", "Transformadores", "I.FP02.08.B",
       r"^(" + "|".join(sorted(list(MODELO_TRAFO) + list(MODELO_TRAFO_USO_REAL), key=len, reverse=True)) + r")\d",
       r"^(?P<modelo>" + "|".join(sorted(list(MODELO_TRAFO) + list(MODELO_TRAFO_USO_REAL), key=len, reverse=True)) + r")"
       r"(?P<potencia>\d{1,3}K\d{0,3})(?P<crono>\d{3})" + VR + "$",
       {"modelo": _campo("Modelo", MODELO_TRAFO | MODELO_TRAFO_USO_REAL), "potencia": _campo("Potencia", tipo="potencia"),
        "crono": _campo("N.º cronológico", tipo="numero"), "version": _campo("Versión", tipo="letra"),
        "revision": _campo("Revisión", tipo="letra")},
       "MODELO + potencia en kVA con K como coma + N.º cronológico (3) + versión + revisión  (ej. TAT100K001AA, TMS0K15003AA)",
       armar=lambda v: f"{v['modelo']}{v['potencia']}{int(v['crono']):03d}{v['version']}{v['revision']}",
       extra=_extra_trafo),
    _f("NUCLEO", "Núcleos", "I.FP02.08.B", r"^[MT]\d{12}",
       r"^(?P<fases>[MT])(?P<seccion>\d{3})(?P<ventana>\d{3})(?P<entrecentro>\d{3})(?P<apilado>\d{3})(?P<fesi>[A-Z])(?P<posiciones>\d)$",
       {"fases": _campo("Tipo", FASES), "seccion": _campo("Sección (cm²)", tipo="numero"), "ventana": _campo("Altura de ventana L (mm)", tipo="numero"),
        "entrecentro": _campo("Entrecentro M (mm)", tipo="numero"), "apilado": _campo("Apilado Ap (mm)", tipo="numero"),
        "fesi": _campo("Fe-Si", FE_SI), "posiciones": _campo("N.º de posiciones", tipo="numero")},
       "X ΦΦΦ ΦΦΦ ΦΦΦ ΦΦΦ X Φ  (tipo, sección, ventana, entrecentro, apilado, Fe-Si, posiciones)",
       armar=lambda v: f"{v['fases']}{int(v['seccion']):03d}{int(v['ventana']):03d}{int(v['entrecentro']):03d}{int(v['apilado']):03d}{v['fesi']}{v['posiciones']}"),
    _f("PY", "Prensayugos", "I.FP02.08.B", r"^PY[MT]\d",
       r"^PY(?P<fases>[MT])(?P<entrecentro>\d{3})(?P<ancho>\d{3})(?P<tensores>[A-Z])(?P<orificios>\d)" + VR + "$",
       {"fases": _campo("Tipo", FASES), "entrecentro": _campo("Entrecentro M (mm)", tipo="numero"), "ancho": _campo("Ancho A (mm)", tipo="numero"),
        "tensores": _campo("Tensores", TENSORES), "orificios": _campo("Orificios", ORIFICIOS),
        "version": _campo("Versión", tipo="letra"), "revision": _campo("Revisión", tipo="letra")},
       "PY X ΦΦΦ ΦΦΦ X Φ X X  (tipo, entrecentro, ancho, tensores, orificios, versión, revisión)",
       armar=lambda v: f"PY{v['fases']}{int(v['entrecentro']):03d}{int(v['ancho']):03d}{v['tensores']}{v['orificios']}{v['version']}{v['revision']}"),
    _f("CH", "Choques", "I.FP02.02.A", r"^CH[\dMU]",
       r"^CH(?P<inductancia>\d*[MU]\d*)(?P<corriente>\d{3})A" + VR + "$",
       {"inductancia": _campo("Inductancia", tipo="inductancia"), "corriente": _campo("Corriente (A)", tipo="numero"),
        "version": _campo("Versión", tipo="letra"), "revision": _campo("Revisión", tipo="letra")},
       "CH + inductancia (4 caracteres, M = coma en mH) + corriente (3) + A + versión + revisión  (ej. CH01M3040ABA = 1,3 mH 40 A)",
       armar=lambda v: f"CH{v['inductancia']}{int(v['corriente']):03d}A{v['version']}{v['revision']}", extra=_extra_ch),
    _f("MCD", "Módulos de cadena de diodos", "I.FP02.02.A", r"^MCD[A-Z]\d",
       r"^MCD(?P<tipo>[A-Z])(?P<tension>\d{1,3})V(?P<corriente>\d{1,3})A(?P<especial>S)?" + VR + "$",
       {"tipo": _campo("Tipo", TIPO_MCD), "tension": _campo("Caída de tensión (V)", tipo="numero"),
        "corriente": _campo("Corriente (A)", tipo="numero"), "especial": _campo("Especial", {"S": "cadena especial"}),
        "version": _campo("Versión", tipo="letra"), "revision": _campo("Revisión", tipo="letra")},
       "MCD + tipo + tensión + V + corriente + A + versión + revisión  (ej. MCDS110V50AAA)",
       armar=lambda v: f"MCD{v['tipo']}{int(v['tension'])}V{int(v['corriente'])}A{v.get('especial', '')}{v['version']}{v['revision']}",
       extra=_extra_mcd),
    _f("MDA", "Módulos de diodo de acople", "I.FP02.02.A", r"^MDA\d",
       r"^MDA(?P<corriente>\d{1,3})A(?P<emplazamiento>SF|P)" + VR + "$",
       {"corriente": _campo("Corriente (A)", tipo="numero"), "emplazamiento": _campo("Emplazamiento", EMPLAZAMIENTO_MDA),
        "version": _campo("Versión", tipo="letra"), "revision": _campo("Revisión", tipo="letra")},
       "MDA + corriente + A + emplazamiento (SF/P) + versión + revisión",
       armar=lambda v: f"MDA{int(v['corriente'])}A{v['emplazamiento']}{v['version']}{v['revision']}"),
    _f("MRC", "Módulos rectificadores controlados", "I.FP02.02.A", r"^MRC\d",
       r"^MRC(?P<corriente>\d{1,3})A(?P<tipo>ST|TT|SM|TM)" + VR + "$",
       {"corriente": _campo("Corriente (A)", tipo="numero"), "tipo": _campo("Tipo", TIPO_MRC),
        "version": _campo("Versión", tipo="letra"), "revision": _campo("Revisión", tipo="letra")},
       "MRC + corriente (A) + A + tipo (ST/TT/SM/TM) + versión + revisión  (ej. MRC100ATTAA)",
       armar=lambda v: f"MRC{int(v['corriente'])}A{v['tipo']}{v['version']}{v['revision']}", extra=_extra_mrc),
]
POR_ID = {f["id"]: f for f in FAMILIAS}

# Codigo hospitalario con el formato anterior a la rev. B del instructivo (ej. EH731D2_08AA).
EH_VIEJO = re.compile(r"^EH(?P<tipo>\d)(?P<potencia>\d)(?P<monitor>\d)(?:D(?P<dlf>\d))?_(?P<salidas>\d{2,4})(?P<vr>[A-Z0-9]{2,4})$")


def normalizar(codigo):
    return re.sub(r"\s+", "", str(codigo or "")).upper()


def _cap(t):
    return t[:1].upper() + t[1:]


def _significado(campo, valor):
    t, tipo = campo["tabla"], campo["tipo"]
    if t and valor in t:
        return t[valor], None
    if tipo == "version_gabinete":
        return ("gabinete línea liviana" if valor >= "M" else "gabinete línea pesada") + f" (versión {valor})", None
    if tipo in ("letra", "letra_o_numero"):
        return valor, None
    if tipo == "numero":
        return str(int(valor)), None
    if tipo == "potencia":
        return f"{_potencia_kva(valor):g} kVA".replace(".", ","), None
    if tipo == "inductancia":
        return _inductancia(valor), None
    if t is not None:
        validos = ", ".join(f"{k}={v}" for k, v in list(t.items())[:12])
        return None, f"{campo['nombre']}: «{valor}» no está en la tabla ({validos}{'…' if len(t) > 12 else ''})."
    return valor, None


def _resumen(fam, g, campos):
    s = {c["clave"]: c["significado"] for c in campos}
    i = fam["id"]
    if i in ("RC", "RD"):
        txt = f"{_cap(s['modelo'])} {s['tension']} {s['corriente']}, {s['cadenas']}, {s['version']}, revisión {g['revision']}"
        extras = [s[k] for k in ("bat", "ip", "com", "mpl", "alarmas", "opcionales") if k in s and g.get(k) not in (None, "0")]
        return txt + (" · " + ", ".join(extras) if extras else " · estándar")
    if i == "SET":
        return f"Cargador SET {s['tension']} {s['corriente']}, {s['cadenas']}, {int(g['modulos'])} módulos de {s['corriente_modulo']}" + (", con baterías" if g.get("bat") else "") + f", versión {g['version']} rev. {g['revision']}"
    if i == "BB":
        return f"Banco de baterías {s['tipo']} con {int(g['cantidad'])} baterías {s['bateria']} de {int(g['ah'])} Ah, versión {g['version']} rev. {g['revision']}"
    if i in ("INV", "EINV"):
        pre = f"Equipo inversor en gabinete de {s['rack']}: " if i == "EINV" else ""
        return pre + f"{_cap(s['modelo'])} {s['entrada']} → {s['salida']}, {int(g['potencia'])} kVA, comunicación {s['version']}, rev. {g['revision']}"
    if i == "SER":
        inv = "sin inversor" if g["tension_inv"] == "0" else f"inversor {s['tension_inv']} {s['potencia_inv']}"
        return f"{_cap(s['modelo'])}: SET {s['tension']} {s['corriente']}, {s['cadenas']}, {inv}, versión {g['version']} rev. {g['revision']}"
    if i == "EH":
        na = f" y {int(g['no_aisladas'])} no aisladas" if g.get("no_aisladas") else ""
        return (f"Equipo hospitalario {s['tipo']} {s['potencia']}, monitor {s['monitor']}, {int(g['aisladas'])} salidas aisladas{na}, "
                f"{s['elec']}, {s['mec']}, {s['dlf']}, versión {g['version']} rev. {g['revision']}")
    if i == "TRAFO":
        gen = " (genérico)" if g["crono"] == "999" else f" N.º {g['crono']}"
        return f"{_cap(s['modelo'])} {s['potencia']}{gen}, versión {g['version']} rev. {g['revision']}"
    if i == "TR_RC":
        return f"{_cap(s['modelo'])} para cargador de {int(g['tension'])} V {int(g['corriente'])} A, versión {g['version']} rev. {g['revision']}"
    if i == "NUCLEO":
        return (f"Núcleo {s['fases']}: sección {int(g['seccion'])} cm², ventana {int(g['ventana'])} mm, entrecentro {int(g['entrecentro'])} mm, "
                f"apilado {int(g['apilado'])} mm, {s['fesi']}, {g['posiciones']} posición(es)")
    if i == "PY":
        return f"Prensayugo {s['fases']}: entrecentro {int(g['entrecentro'])} mm, ancho {int(g['ancho'])} mm, {s['tensores']}, {s['orificios']}, versión {g['version']} rev. {g['revision']}"
    if i == "CH":
        return f"Choque de {s['inductancia']}, {int(g['corriente'])} A, versión {g['version']} rev. {g['revision']}"
    if i == "MCD":
        return f"Módulo de {s['tipo']} de {int(g['tension'])} V {int(g['corriente'])} A" + (" (especial)" if g.get("especial") else "") + f", versión {g['version']} rev. {g['revision']}"
    if i == "MDA":
        return f"Módulo de diodo de acople {int(g['corriente'])} A, {s['emplazamiento']}, versión {g['version']} rev. {g['revision']}"
    if i == "MRC":
        return f"Módulo rectificador {s['tipo']} {int(g['corriente'])} A, versión {g['version']} rev. {g['revision']}"
    return ""


def modelo_comercial(lectura):
    """Nombre de modelo que va en las listas de materiales (ej. RCTI-110V-50A-CD-L). Solo RC y RD."""
    if not lectura.get("valido") or lectura["familia"] not in ("RC", "RD"):
        return ""
    g = lectura["partes"]
    nom = NOMBRE_COMERCIAL.get(g["modelo"])
    if not nom or g["tension"] not in TENSION_CC_CORTA or g["corriente"] not in CORRIENTE or g["cadenas"] not in CADENAS_CORTO:
        return ""
    return f"{nom}-{TENSION_CC_CORTA[g['tension']]}-{CORRIENTE[g['corriente']]}A-{CADENAS_CORTO[g['cadenas']]}-{'L' if g['version'] >= 'M' else 'P'}"


def leer(codigo):
    """Lee un codigo. Devuelve familia, si es valido, errores, avisos, cada parte con su significado y un resumen en texto."""
    c = normalizar(codigo)
    out = {"codigo": c, "familia": None, "nombre_familia": "", "instructivo": "", "formato": "", "valido": False,
           "errores": [], "avisos": [], "partes": {}, "campos": [], "descripcion": ""}
    if not c:
        out["errores"].append("Código vacío.")
        return out
    fam = next((f for f in FAMILIAS if f["detecta"].match(c)), None)
    if not fam:
        m = EH_VIEJO.match(c)
        if m:
            out.update(familia="EH", nombre_familia="Equipos hospitalarios", instructivo="I.FP02.10.C",
                       formato=POR_ID["EH"]["formato"])
            out["errores"].append("Codificación hospitalaria anterior (obsoleta desde la rev. B del instructivo). "
                                  "Falta opcional eléctrico, opcional mecánico y DLF en la posición nueva.")
            return out
        for pat, nombre in SIN_INSTRUCTIVO:
            if re.match(pat, c):
                out["nombre_familia"] = nombre
                out["avisos"].append(f"Familia sin instructivo de codificación ({nombre}): no se puede validar.")
                return out
        out["avisos"].append("No coincide con ninguna familia de los instructivos.")
        return out
    out.update(familia=fam["id"], nombre_familia=fam["nombre"], instructivo=fam["instructivo"], formato=fam["formato"])
    m = fam["patron"].match(c)
    if not m and fam["id"] == "EH" and EH_VIEJO.match(c):
        out["errores"].append("Codificación hospitalaria anterior (obsoleta desde la rev. B del instructivo). "
                              "Falta opcional eléctrico, opcional mecánico y DLF en la posición nueva.")
        return out
    if not m and fam["id"] == "TRAFO" and re.match(r"^(TMH|AMH)\d{2,3}K?T\d{3}", c):
        out["errores"].append("Lleva «T» después de la potencia (¿trifásico?): el instructivo I.FP02.08.B no lo prevé. "
                              "Formato esperado: MODELO + potencia con K como coma + cronológico + versión + revisión.")
        return out
    if not m:
        out["errores"].append(f"No respeta el formato de {fam['nombre']}: {fam['formato']}.")
        return out
    g = {k: v for k, v in m.groupdict().items() if v is not None}
    out["partes"] = g
    for clave, campo in fam["campos"].items():
        if clave not in g:
            continue
        sig, err = _significado(campo, g[clave])
        if err:
            out["errores"].append(err)
        out["campos"].append({"clave": clave, "campo": campo["nombre"], "valor": g[clave], "significado": sig or "?"})
    if fam["extra"]:
        fam["extra"](g, out["avisos"], out["errores"])
    out["valido"] = not out["errores"]
    if out["valido"]:
        out["descripcion"] = _resumen(fam, g, out["campos"])
        mc = modelo_comercial(out)
        if mc:
            out["modelo_comercial"] = mc
    return out


def generar(familia, valores):
    """Arma un codigo de la familia con los valores dados (claves = nombres de las partes, ej. tension='4')."""
    fam = POR_ID.get(str(familia).upper())
    if not fam or not fam["armar"]:
        raise ValueError(f"Familia desconocida: {familia}. Opciones: {', '.join(POR_ID)}.")
    v = {k: normalizar(x) for k, x in (valores or {}).items() if x not in (None, "")}
    v.setdefault("revision", "A")
    try:
        codigo = fam["armar"](v)
    except KeyError as e:
        falta = fam["campos"].get(e.args[0], {}).get("nombre", e.args[0])
        raise ValueError(f"Falta el dato «{falta}».")
    except ValueError:
        raise ValueError("Hay un dato numérico mal cargado.")
    lectura = leer(codigo)
    if lectura["familia"] != fam["id"]:
        lectura["errores"].append("El código armado no se reconoce como de esta familia: revisar los datos.")
        lectura["valido"] = False
    return lectura


_TRAFO_RE = POR_ID["TRAFO"]["patron"]


def siguiente_cronologico(modelo, potencia, existentes):
    """Proximo N.º cronologico para MODELO+POTENCIA (ej. 'TAT', '100K') segun los codigos existentes.
    Regla I.FP02.08.B: mirar el ultimo cargado en Magnus para ese tipo y potencia y sumar 1. 999 es generico."""
    modelo, potencia = normalizar(modelo), normalizar(potencia)
    kva = _potencia_kva(potencia)
    usados = set()
    for c in existentes:
        m = _TRAFO_RE.match(normalizar(c))
        # compara la potencia en kVA: 3K, 03K y 003K son la misma potencia
        if m and m["modelo"] == modelo and _potencia_kva(m["potencia"]) == kva and m["crono"] != "999":
            usados.add(int(m["crono"]))
    n = (max(usados) + 1) if usados else 1
    if n >= 999:
        raise ValueError(f"No quedan números cronológicos libres para {modelo}{potencia}.")
    return f"{n:03d}"


def familias():
    """Para pantallas: familias, formato, partes y tablas validas."""
    res = []
    for f in FAMILIAS:
        res.append({"id": f["id"], "nombre": f["nombre"], "instructivo": f["instructivo"], "formato": f["formato"],
                    "partes": [{"clave": k, "nombre": c["nombre"], "opciones": c["tabla"] or {}, "tipo": c["tipo"] or "tabla"}
                               for k, c in f["campos"].items()]})
    return res
