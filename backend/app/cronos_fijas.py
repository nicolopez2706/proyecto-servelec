"""Cronos · tareas que se repiten.

Dos clases de «tareas fijas», siempre dentro de un grupo de trabajo:

  - Mensuales  (tipo «mensual»): se repiten todos los meses. Pensadas para Administración (liquidaciones, cierres,
    conciliaciones...). Cada grupo tiene un proyecto especial por mes («Diciembre 2026») que el portal arma solo,
    el primer día que alguien entra en el mes, con una copia de cada tarea mensual. Esas copias se cronometran, se
    derivan y cambian de estado como cualquier tarea; así se ve si todas las tareas del mes quedaron completadas.
    Lo que no se completó queda en su mes (el mes siguiente arranca limpio).
    Al crear una tarea en un mes se elige: solo ese mes, ese mes y todos los siguientes, o todos los meses a partir del próximo.

  - De proyecto (tipo «proyecto»): la lista de tareas que siempre lleva un proyecto del grupo (Ingeniería). Al crear un
    proyecto nuevo se cargan solas (se puede elegir no cargarlas).

Una tarea fija nunca se borra de verdad: «dejar de repetir» la da de baja para los meses o proyectos que vengan,
y lo ya creado queda como está. Todo queda en la auditoría de tiempos."""
import calendar
import datetime as dt
import sqlite3

from .db import connect
from .permissions import PermissionDenied
from . import cronos as C

TIPOS = {"mensual": "Todos los meses", "proyecto": "En cada proyecto nuevo"}
REPETIR = {"no": "Solo este mes", "si": "Este mes y todos los siguientes", "proximo": "Todos los meses, a partir del próximo"}
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
AUTO = "Portal (automático)"          # quien figura como autor de lo que arma el portal solo


# ------------------------------------------------------------------ meses
def mes_actual():
    return C.ahora().strftime("%Y-%m")


def _mes(v, vacio_ok=True):
    s = str(v or "").strip()[:7]
    if not s:
        if vacio_ok:
            return mes_actual()
        raise ValueError("Falta el mes.")
    try:
        d = dt.date.fromisoformat(s + "-01")
    except ValueError:
        raise ValueError(f"El mes no es válido: {v}. Usá AAAA-MM.")
    if d.year < 2020 or d.year > 2100:
        raise ValueError(f"El mes no es válido: {v}.")
    return s


def mes_siguiente(mes, n=1):
    y, m = int(mes[:4]), int(mes[5:7]) - 1 + n
    return f"{y + m // 12:04d}-{m % 12 + 1:02d}"


def nombre_mes(mes):
    return f"{MESES[int(mes[5:7]) - 1].capitalize()} {mes[:4]}"


def _vence_en(mes, dia):
    """Fecha de entrega de una tarea mensual: el día pedido de ese mes (si el mes es más corto, el último día)."""
    if not dia:
        return None
    y, m = int(mes[:4]), int(mes[5:7])
    return dt.date(y, m, min(int(dia), calendar.monthrange(y, m)[1])).isoformat()


def _dia(v, tipo):
    if v in (None, ""):
        return None
    try:
        n = int(float(str(v).replace(",", ".")))
    except ValueError:
        raise ValueError("El día tiene que ser un número.")
    if tipo == "mensual" and not 1 <= n <= 31:
        raise ValueError("El día del mes tiene que ir del 1 al 31.")
    if tipo == "proyecto" and not 0 <= n <= 3650:
        raise ValueError("Los días para la entrega tienen que ir de 0 a 3650.")
    return n


# ------------------------------------------------------------------ crear copias de las tareas fijas
def _copiar(con, plantilla, proyecto_id, grupo_id, vence, nota):
    """Crea la tarea a partir de la tarea fija (si ya existe en ese proyecto, no hace nada). Devuelve el id o None."""
    resp = plantilla["responsable"] if plantilla["responsable"] and C._miembro(con, grupo_id, plantilla["responsable"]) else None
    t = C._iso(C.ahora())
    cur = con.execute("INSERT OR IGNORE INTO cr_tareas(proyecto_id,titulo,descripcion,estado,prioridad,responsable,vence,estimado_h,"
                      "creado_por,creado_en,actualizado_en,plantilla_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                      (proyecto_id, plantilla["titulo"], plantilla["descripcion"], "pendiente", plantilla["prioridad"], resp, vence,
                       plantilla["estimado_h"], AUTO, t, t, plantilla["id"]))
    if not cur.rowcount:
        return None
    tid = cur.lastrowid
    if resp:
        con.execute("INSERT INTO cr_derivaciones(tarea_id,de,para,por,en,nota) VALUES(?,?,?,?,?,?)", (tid, None, resp, AUTO, t, nota))
    return tid


def _proyecto_mes(con, gid, mes, crear, por=AUTO):
    """El proyecto que agrupa las tareas de un mes del grupo. Con crear=True lo crea si no existe."""
    p = con.execute("SELECT * FROM cr_proyectos WHERE grupo_id=? AND mes=?", (gid, mes)).fetchone()
    if p or not crear:
        return p
    t = C._iso(C.ahora())
    y, m = int(mes[:4]), int(mes[5:7])
    fin = dt.date(y, m, calendar.monthrange(y, m)[1]).isoformat()
    try:
        cur = con.execute("INSERT INTO cr_proyectos(grupo_id,nombre,descripcion,cliente,estado,vence,tarifa,creado_por,creado_en,"
                          "actualizado_en,mes) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                          (gid, nombre_mes(mes), "Tareas del mes.", "", "planificado", fin, None,
                           por["email"] if isinstance(por, dict) else por, t, t, mes))
    except sqlite3.IntegrityError:                     # otro pedido lo creó al mismo tiempo
        return con.execute("SELECT * FROM cr_proyectos WHERE grupo_id=? AND mes=?", (gid, mes)).fetchone()
    C._aud(con, por, "Armó las tareas del mes", "proyecto", cur.lastrowid, despues={"mes": mes}, grupo_id=gid, proyecto_id=cur.lastrowid)
    return _proyecto(con, cur.lastrowid)


def _proyecto(con, pid):
    return con.execute("SELECT * FROM cr_proyectos WHERE id=?", (pid,)).fetchone()


def _mensuales_de(con, gid, mes):
    """Tareas mensuales que corresponden a ese mes (dadas de alta antes o en ese mes, y no dadas de baja antes)."""
    return con.execute("SELECT * FROM cr_plantillas WHERE grupo_id=? AND tipo='mensual' AND COALESCE(desde_mes,'0000-00')<=? "
                       "AND (hasta_mes IS NULL OR hasta_mes>=?) ORDER BY orden, id", (gid, mes, mes)).fetchall()


def asegurar_mes(con, gid, mes=None, crear=False, por=AUTO):
    """Arma (o completa) las tareas del mes de un grupo. Solo copia tareas fijas en el mes en curso: los meses pasados
    quedan como estaban y los futuros se completan cuando llegan. Devuelve el proyecto del mes (o None si no hay)."""
    mes = mes or mes_actual()
    g = C._grupo(con, gid)
    if g["archivado"]:
        return _proyecto_mes(con, gid, mes, False)
    plantillas = _mensuales_de(con, gid, mes) if mes == mes_actual() else []
    p = _proyecto_mes(con, gid, mes, crear or bool(plantillas), por)
    if p and plantillas and p["estado"] not in C.PROYECTO_CERRADO:
        hechas = 0
        for pl in plantillas:
            if _copiar(con, pl, p["id"], gid, _vence_en(mes, pl["dia"]), "Tarea mensual"):
                hechas += 1
        if hechas:
            C._aud(con, AUTO, "Copió las tareas mensuales", "proyecto", p["id"], despues={"mes": mes, "tareas": hechas},
                   grupo_id=gid, proyecto_id=p["id"])
    return p


def generar_meses(gids=None):
    """Arma el mes en curso de los grupos que tienen tareas mensuales (al arrancar el portal y cada vez que alguien entra)."""
    con = connect()
    try:
        q = "SELECT DISTINCT p.grupo_id FROM cr_plantillas p JOIN cr_grupos g ON g.id=p.grupo_id WHERE p.tipo='mensual' AND g.archivado=0"
        todos = [r["grupo_id"] for r in con.execute(q)]
        hechos = 0
        for gid in todos:
            if gids is not None and gid not in gids:
                continue
            if asegurar_mes(con, gid):
                hechos += 1
        con.commit()
        return hechos
    finally:
        con.close()


def copiar_fijas_proyecto(con, gid, pid, creado):
    """Al crear un proyecto: carga las tareas fijas de proyecto del grupo. Devuelve cuántas se cargaron."""
    n = 0
    base = dt.date.fromisoformat(creado[:10])
    for pl in con.execute("SELECT * FROM cr_plantillas WHERE grupo_id=? AND tipo='proyecto' AND activa=1 ORDER BY orden, id", (gid,)).fetchall():
        vence = (base + dt.timedelta(days=pl["dia"])).isoformat() if pl["dia"] is not None else None
        if _copiar(con, pl, pid, gid, vence, "Tarea fija del proyecto"):
            n += 1
    return n


# ------------------------------------------------------------------ alta, edición y baja de tareas fijas
def _plantilla(con, plid):
    p = con.execute("SELECT * FROM cr_plantillas WHERE id=?", (plid,)).fetchone()
    if not p:
        raise LookupError("No existe esa tarea fija.")
    return p


def _gestiona_fijas(con, u, gid):
    """Las tareas fijas de un grupo las cargan y cambian sus miembros, Gerencia y Sistemas."""
    if C.es_admin(u) or C._miembro(con, gid, u["email"]):
        return
    raise PermissionDenied("Solo los miembros del grupo, Gerencia o Sistemas pueden cambiar sus tareas fijas.")


def _datos(con, gid, tipo, d, previo=None):
    """Valida los campos de una tarea fija. Con previo, solo los que vienen en d."""
    out = {}
    if previo is None or "titulo" in d:
        out["titulo"] = C._txt(d.get("titulo"), "el título de la tarea", 160, True)
    if previo is None or "descripcion" in d:
        out["descripcion"] = C._txt(d.get("descripcion"), "la descripción", 4000)
    if previo is None or "responsable" in d:
        r = str(d.get("responsable") or "").strip().lower() or None
        if r and not C._miembro(con, gid, r):
            raise ValueError("El responsable tiene que ser miembro del grupo.")
        out["responsable"] = r
    if previo is None or "prioridad" in d:
        pr = d.get("prioridad") or "media"
        if pr not in C.PRIORIDADES:
            raise ValueError("Prioridad inválida.")
        out["prioridad"] = pr
    if previo is None or "estimado_h" in d:
        out["estimado_h"] = C._num(d.get("estimado_h"), "la estimación en horas")
    if previo is None or "dia" in d:
        out["dia"] = _dia(d.get("dia"), tipo)
    if previo is None or "orden" in d:
        try:
            out["orden"] = int(d.get("orden") or 0)
        except (TypeError, ValueError):
            raise ValueError("El orden tiene que ser un número.")
    return out


def _orden_siguiente(con, gid, tipo):
    return (con.execute("SELECT MAX(orden) FROM cr_plantillas WHERE grupo_id=? AND tipo=?", (gid, tipo)).fetchone()[0] or 0) + 10


def crear_fija(u, gid, tipo, datos, repetir="si", mes=None):
    """Da de alta una tarea fija. Si es mensual, repetir dice desde cuándo («si»: desde el mes indicado, que se arma ya;
    «proximo»: desde el mes siguiente)."""
    C._req(u)
    if tipo not in TIPOS:
        raise ValueError("Tipo de tarea fija inválido.")
    con = connect()
    try:
        g = C._grupo(con, gid)
        _gestiona_fijas(con, u, gid)
        if g["archivado"]:
            raise ValueError("El grupo está archivado.")
        d = _datos(con, gid, tipo, datos)
        if "orden" not in datos or datos.get("orden") in (None, ""):
            d["orden"] = _orden_siguiente(con, gid, tipo)
        desde = None
        if tipo == "mensual":
            mes = _mes(mes)
            if mes < mes_actual():
                raise ValueError("Una tarea que se repite se carga desde el mes en curso en adelante.")
            if repetir not in ("si", "proximo"):
                raise ValueError("Elegí desde cuándo se repite.")
            desde = mes if repetir == "si" else mes_siguiente(mes)
        t = C._iso(C.ahora())
        cur = con.execute("INSERT INTO cr_plantillas(grupo_id,tipo,titulo,descripcion,responsable,prioridad,estimado_h,dia,orden,"
                          "desde_mes,creado_por,creado_en,actualizado_en) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (gid, tipo, d["titulo"], d["descripcion"], d["responsable"], d["prioridad"], d["estimado_h"], d["dia"],
                           d["orden"], desde, u["email"], t, t))
        plid = cur.lastrowid
        C._aud(con, u, "Creó una tarea mensual" if tipo == "mensual" else "Creó una tarea fija de proyecto", "tarea fija", plid,
               d["responsable"], despues=d | ({"desde": desde} if desde else {}), grupo_id=gid)
        tarea = None
        if tipo == "mensual":
            # la copia de este mes se crea ya (si el mes en curso es el elegido) o, para un mes futuro, cuando llegue
            p = _proyecto_mes(con, gid, desde, desde == mes_actual(), u)
            if p and desde == mes_actual():
                tarea = _copiar(con, _plantilla(con, plid), p["id"], gid, _vence_en(desde, d["dia"]), "Tarea mensual")
        con.commit()
        return {"id": plid, "tarea_id": tarea, "desde": desde}
    finally:
        con.close()


def editar_fija(u, plid, datos):
    """Cambia una tarea fija. Vale para los meses o proyectos que vengan; la copia del mes en curso también se
    actualiza si todavía nadie la empezó (sigue Pendiente y sin tiempo cargado)."""
    C._req(u)
    con = connect()
    try:
        pl = _plantilla(con, plid)
        _gestiona_fijas(con, u, pl["grupo_id"])
        if not pl["activa"]:
            raise ValueError("Esa tarea fija está dada de baja.")
        nuevo = _datos(con, pl["grupo_id"], pl["tipo"], datos, previo=pl)
        antes = {k: pl[k] for k in nuevo if nuevo[k] != pl[k]}
        despues = {k: nuevo[k] for k in antes}
        if not despues:
            return {"ok": True, "sin_cambios": True}
        t = C._iso(C.ahora())
        sets = ", ".join(f"{k}=?" for k in despues)
        con.execute(f"UPDATE cr_plantillas SET {sets}, actualizado_en=? WHERE id=?", (*despues.values(), t, plid))
        C._aud(con, u, "Editó una tarea fija", "tarea fija", plid, nuevo.get("responsable", pl["responsable"]), antes, despues,
               grupo_id=pl["grupo_id"])
        actualizada = False
        if pl["tipo"] == "mensual":
            p = _proyecto_mes(con, pl["grupo_id"], mes_actual(), False)
            tarea = con.execute("SELECT * FROM cr_tareas WHERE proyecto_id=? AND plantilla_id=?", (p["id"], plid)).fetchone() if p else None
            if tarea and tarea["estado"] == "pendiente" and not con.execute(
                    "SELECT 1 FROM cr_registros WHERE tarea_id=? AND eliminado=0", (tarea["id"],)).fetchone():
                cambios = {k: v for k, v in despues.items() if k in ("titulo", "descripcion", "prioridad", "estimado_h", "responsable")}
                if "dia" in despues:
                    cambios["vence"] = _vence_en(mes_actual(), despues["dia"])
                if cambios:
                    con.execute(f"UPDATE cr_tareas SET {', '.join(f'{k}=?' for k in cambios)}, actualizado_en=? WHERE id=?",
                                (*cambios.values(), t, tarea["id"]))
                    if "responsable" in cambios and cambios["responsable"] != tarea["responsable"] and cambios["responsable"]:
                        con.execute("INSERT INTO cr_derivaciones(tarea_id,de,para,por,en,nota) VALUES(?,?,?,?,?,?)",
                                    (tarea["id"], tarea["responsable"], cambios["responsable"], u["email"], t, "Cambió la tarea mensual"))
                    C._aud(con, u, "Editó la tarea", "tarea", tarea["id"], cambios.get("responsable", tarea["responsable"]),
                           {k: tarea[k] for k in cambios}, cambios, "Se cambió la tarea mensual", grupo_id=pl["grupo_id"],
                           proyecto_id=p["id"], tarea_id=tarea["id"])
                    actualizada = True
        con.commit()
        return {"ok": True, "tarea_del_mes_actualizada": actualizada}
    finally:
        con.close()


def baja_fija(u, plid, motivo=""):
    """Deja de repetir una tarea fija. Lo ya creado (la copia de este mes, las tareas de proyectos existentes) queda."""
    C._req(u)
    con = connect()
    try:
        pl = _plantilla(con, plid)
        _gestiona_fijas(con, u, pl["grupo_id"])
        if not pl["activa"]:
            raise ValueError("Esa tarea fija ya estaba dada de baja.")
        hasta = None
        if pl["tipo"] == "mensual":
            hasta = mes_actual()
            if pl["desde_mes"] and pl["desde_mes"] > hasta:      # todavía no había empezado: no queda en ningún mes
                hasta = mes_siguiente(pl["desde_mes"], -1)
        con.execute("UPDATE cr_plantillas SET activa=0, hasta_mes=?, actualizado_en=? WHERE id=?", (hasta, C._iso(C.ahora()), plid))
        C._aud(con, u, "Dejó de repetir una tarea fija", "tarea fija", plid, pl["responsable"], {"titulo": pl["titulo"], "activa": True},
               {"activa": False} | ({"hasta": hasta} if hasta else {}), C._txt(motivo, "el comentario", 300), grupo_id=pl["grupo_id"])
        con.commit()
        return {"ok": True}
    finally:
        con.close()


def _fija_dict(p, nombres):
    return {"id": p["id"], "tipo": p["tipo"], "titulo": p["titulo"], "descripcion": p["descripcion"], "responsable": p["responsable"],
            "responsable_nombre": nombres.get(p["responsable"], p["responsable"] or ""), "prioridad": p["prioridad"],
            "estimado_h": p["estimado_h"], "dia": p["dia"], "orden": p["orden"], "desde_mes": p["desde_mes"],
            "hasta_mes": p["hasta_mes"], "activa": bool(p["activa"])}


def listar_fijas(con, gid, tipo, nombres, solo_activas=True):
    q = "SELECT * FROM cr_plantillas WHERE grupo_id=? AND tipo=?" + (" AND activa=1" if solo_activas else "") + " ORDER BY activa DESC, orden, id"
    return [_fija_dict(p, nombres) for p in con.execute(q, (gid, tipo))]


# ------------------------------------------------------------------ pantalla «Tareas del mes»
def _avance(con, pid):
    n = {r["estado"]: r["n"] for r in con.execute("SELECT estado, COUNT(*) n FROM cr_tareas WHERE proyecto_id=? GROUP BY estado", (pid,))}
    total = sum(n.values())
    canceladas = n.get("cancelada", 0)
    hechas = n.get("completada", 0)
    hoy = C.ahora().date().isoformat()
    atrasadas = con.execute("SELECT COUNT(*) FROM cr_tareas WHERE proyecto_id=? AND vence<? AND estado NOT IN ('completada','cancelada')",
                            (pid, hoy)).fetchone()[0]
    return {"total": total, "completadas": hechas, "canceladas": canceladas, "abiertas": total - hechas - canceladas,
            "atrasadas": atrasadas, "por_estado": n, "completo": total > 0 and total == hechas + canceladas}


def resumen_meses(con, u, gids=None):
    """Para «Mi tablero» e «Inicio»: el avance del mes en curso en cada grupo con tareas mensuales."""
    mes = mes_actual()
    out = []
    ids = gids if gids is not None else C._grupos_de(con, u)
    for gid in ids:
        p = _proyecto_mes(con, gid, mes, False)
        if not p:
            continue
        g = C._grupo(con, gid)
        if g["archivado"]:
            continue
        a = _avance(con, p["id"])
        mias = con.execute("SELECT COUNT(*) FROM cr_tareas WHERE proyecto_id=? AND responsable=? AND estado NOT IN ('completada','cancelada')",
                           (p["id"], u["email"])).fetchone()[0]
        out.append({"grupo_id": gid, "grupo": g["nombre"], "mes": mes, "nombre_mes": nombre_mes(mes), "proyecto_id": p["id"],
                    "mias_abiertas": mias, **a})
    return out


def ver_mes(u, gid, mes=None):
    C._req(u)
    mes = _mes(mes)
    con = connect()
    try:
        g = C._grupo(con, gid)
        C._ver_grupo(con, u, gid)
        p = asegurar_mes(con, gid, mes)
        con.commit()
        nombres = C._nombres(con)
        tareas = []
        if p:
            tareas = [C._tarea_corta(con, t, nombres, u["email"]) | {"fija": t["plantilla_id"] is not None} for t in con.execute(
                "SELECT * FROM cr_tareas WHERE proyecto_id=? ORDER BY CASE WHEN estado IN ('completada','cancelada') THEN 1 ELSE 0 END, "
                "COALESCE(vence,'9999'), CASE prioridad WHEN 'urgente' THEN 0 WHEN 'alta' THEN 1 WHEN 'media' THEN 2 ELSE 3 END, id", (p["id"],))]
        seg = sum(t["segundos"] for t in tareas)
        meses = []
        for r in con.execute("SELECT id, mes FROM cr_proyectos WHERE grupo_id=? AND mes IS NOT NULL ORDER BY mes DESC LIMIT 24", (gid,)):
            meses.append({"mes": r["mes"], "nombre_mes": nombre_mes(r["mes"]), **_avance(con, r["id"])})
        miembros = [{"email": m["email"], "nombre": nombres.get(m["email"], m["email"])}
                    for m in con.execute("SELECT email FROM cr_miembros WHERE grupo_id=? ORDER BY email", (gid,))]
        actual = mes_actual()
        es_miembro = bool(C._miembro(con, gid, u["email"]))
        return {"grupo_id": gid, "grupo": g["nombre"], "grupo_archivado": bool(g["archivado"]), "mes": mes, "nombre_mes": nombre_mes(mes),
                "mes_actual": actual, "anterior": mes_siguiente(mes, -1), "siguiente": mes_siguiente(mes),
                "proyecto_id": p["id"] if p else None, "proyecto_estado": p["estado"] if p else None,
                "tareas": tareas, "segundos": seg, "avance": _avance(con, p["id"]) if p else None, "meses": meses,
                "fijas": listar_fijas(con, gid, "mensual", nombres), "miembros": miembros, "soy_miembro": es_miembro,
                "puede_cargar": not g["archivado"] and (es_miembro or C.es_admin(u)) and (mes >= actual or p is not None),
                "puede_repetir": not g["archivado"] and (es_miembro or C.es_admin(u)) and mes >= actual,
                "admin": C.es_admin(u)}
    finally:
        con.close()


def crear_tarea_mes(u, gid, mes, datos):
    """Nueva tarea desde la pantalla del mes: repetir = «no» (solo ese mes), «si» (ese mes y los siguientes) o «proximo»."""
    C._req(u)
    mes = _mes(mes)
    repetir = str(datos.get("repetir") or "no")
    if repetir not in REPETIR:
        raise ValueError("Elegí si la tarea se repite.")
    if repetir != "no":
        return crear_fija(u, gid, "mensual", datos, repetir, mes)
    con = connect()
    try:
        g = C._grupo(con, gid)
        C._ver_grupo(con, u, gid)
        if g["archivado"]:
            raise ValueError("El grupo está archivado.")
        p = _proyecto_mes(con, gid, mes, mes >= mes_actual(), u)
        if not p:
            raise ValueError("Ese mes ya pasó y no tiene tareas: no se pueden sumar tareas a meses pasados.")
        con.commit()
    finally:
        con.close()
    if not datos.get("vence") and datos.get("dia"):
        datos = dict(datos, vence=_vence_en(mes, _dia(datos.get("dia"), "mensual")))
    r = C.crear_tarea(u, p["id"], datos.get("titulo"), datos.get("descripcion", ""), datos.get("responsable"), datos.get("vence"),
                      datos.get("prioridad", "media"), datos.get("estimado_h"))
    return {"id": None, "tarea_id": r["id"], "desde": None}


def meses_resumen(u):
    """Pantalla general «Tareas del mes»: cada grupo donde está la persona, con el avance del mes en curso y
    los meses anteriores que quedaron incompletos."""
    C._req(u)
    con = connect()
    try:
        gids = C._grupos_de(con, u)
        for gid in gids:
            if not C._grupo(con, gid)["archivado"]:
                asegurar_mes(con, gid)
        con.commit()
        actual = mes_actual()
        out = []
        for g in con.execute("SELECT * FROM cr_grupos WHERE archivado=0 ORDER BY nombre"):
            if g["id"] not in gids:
                continue
            p = _proyecto_mes(con, g["id"], actual, False)
            fijas = con.execute("SELECT COUNT(*) FROM cr_plantillas WHERE grupo_id=? AND tipo='mensual' AND activa=1", (g["id"],)).fetchone()[0]
            pend = []
            for r in con.execute("SELECT id, mes FROM cr_proyectos WHERE grupo_id=? AND mes IS NOT NULL AND mes<? ORDER BY mes DESC LIMIT 12",
                                 (g["id"], actual)):
                a = _avance(con, r["id"])
                if a["abiertas"]:
                    pend.append({"mes": r["mes"], "nombre_mes": nombre_mes(r["mes"]), "abiertas": a["abiertas"]})
            if not (p or fijas or pend or C._miembro(con, g["id"], u["email"])):
                continue            # Gerencia/Sistemas ven todos los grupos: acá solo los que usan tareas del mes o donde están
            out.append({"grupo_id": g["id"], "grupo": g["nombre"], "fijas": fijas, "mes": actual, "nombre_mes": nombre_mes(actual),
                        "avance": _avance(con, p["id"]) if p else None,
                        "mias_abiertas": con.execute("SELECT COUNT(*) FROM cr_tareas WHERE proyecto_id=? AND responsable=? AND "
                                                     "estado NOT IN ('completada','cancelada')", (p["id"], u["email"])).fetchone()[0] if p else 0,
                        "meses_incompletos": pend})
        return {"mes": actual, "nombre_mes": nombre_mes(actual), "grupos": out}
    finally:
        con.close()
