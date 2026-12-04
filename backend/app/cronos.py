"""Cronos: grupos de trabajo, proyectos, tareas y cronómetro de tiempos.

Cómo se organiza
  Grupo de trabajo  (lo crean Gerencia o Sistemas, que también suman a los colaboradores)
    └─ Proyecto      (lo crea cualquier miembro del grupo)
         └─ Tarea    (la crea cualquier miembro; tiene un responsable, y se puede derivar a otro miembro)
              └─ Registros de tiempo (cada «iniciar → pausar» del cronómetro es un registro; se suman)

Reglas principales
  - Cada persona tiene como mucho UN cronómetro corriendo: si inicia otra tarea, la anterior se pausa sola.
  - Los tiempos los corrige Gerencia o Sistemas; un colaborador puede corregir los suyos solo si tiene permiso vigente.
  - Toda corrección pide un motivo y queda en la auditoría con el «antes» y el «después». Nada se borra de verdad:
    un registro eliminado queda marcado y se puede restaurar.
  - El valor hora de cada persona (y la tarifa de facturación de cada proyecto) los ven y cargan solo Gerencia y Sistemas.

Tareas que se repiten (todos los meses, o en cada proyecto nuevo del grupo): ver cronos_fijas.py.

No depende de FastAPI: se prueba solo (tests/test_cronos.py y tests/test_cronos_fijas.py)."""
import base64
import datetime as dt
import io
import json
import os

from .db import connect
from .permissions import PermissionDenied, SERVICE_ROLE, can, require

# ------------------------------------------------------------------ catálogos
ESTADOS_TAREA = {
    "pendiente": "Pendiente",          # creada, todavía nadie arrancó
    "en_proceso": "En proceso",        # alguien la está trabajando (se pone sola al iniciar el cronómetro)
    "en_espera": "En espera",          # frenada por algo externo (material, respuesta de un cliente, otra área)
    "en_revision": "En revisión",      # terminada por quien la hizo, falta que alguien la controle
    "completada": "Completada",        # cerrada
    "cancelada": "Cancelada",          # no se va a hacer
}
ESTADOS_PROYECTO = {
    "planificado": "Planificado",
    "en_proceso": "En proceso",
    "en_espera": "En espera",
    "completado": "Completado",
    "cancelado": "Cancelado",
}
PRIORIDADES = {"baja": "Baja", "media": "Media", "alta": "Alta", "urgente": "Urgente"}
TAREA_CERRADA = {"completada", "cancelada"}
PROYECTO_CERRADO = {"completado", "cancelado"}
ORIGENES = {"cronometro": "Cronómetro", "manual": "Carga manual"}
AGRUPACIONES = {"persona": "Trabajador", "proyecto": "Proyecto", "tarea": "Tarea", "grupo": "Grupo",
                "dia": "Día", "semana": "Semana", "mes": "Mes", "estado_tarea": "Estado de la tarea"}
MAX_REGISTRO_H = 24            # un registro no puede durar más (si fue más largo, se carga en dos)


def aviso_horas():
    """CRONO_AVISO_HORAS en .env: a partir de cuántas horas seguidas un cronómetro corriendo se marca como «¿se olvidó?»."""
    try:
        return max(1.0, float(os.getenv("CRONO_AVISO_HORAS", "9")))
    except ValueError:
        return 9.0


def moneda():
    return os.getenv("CRONO_MONEDA", "$").strip() or "$"


# ------------------------------------------------------------------ utilidades
def ahora():
    return dt.datetime.now().replace(microsecond=0)


def _iso(d):
    return d.isoformat(timespec="seconds") if d else None


def _parse_dt(v, campo="fecha y hora"):
    """Acepta '2026-12-02T09:30', '2026-12-02 09:30:15', etc."""
    if isinstance(v, dt.datetime):
        return v.replace(microsecond=0)
    s = str(v or "").strip().replace(" ", "T")
    if not s:
        raise ValueError(f"Falta la {campo}.")
    try:
        d = dt.datetime.fromisoformat(s)
    except ValueError:
        raise ValueError(f"La {campo} no es válida: {v}.")
    if d.tzinfo:
        d = d.astimezone().replace(tzinfo=None)
    return d.replace(microsecond=0)


def _parse_date(v, campo="fecha", vacio_ok=True):
    s = str(v or "").strip()
    if not s:
        if vacio_ok:
            return None
        raise ValueError(f"Falta la {campo}.")
    try:
        return dt.date.fromisoformat(s[:10])
    except ValueError:
        raise ValueError(f"La {campo} no es válida: {v}.")


def _num(v, campo, minimo=0.0, vacio_ok=True):
    if v in (None, ""):
        if vacio_ok:
            return None
        raise ValueError(f"Falta {campo}.")
    try:
        n = float(str(v).replace(",", "."))
    except ValueError:
        raise ValueError(f"{campo[0].upper() + campo[1:]} tiene que ser un número.")
    if n < minimo:
        raise ValueError(f"{campo[0].upper() + campo[1:]} no puede ser menor que {minimo:g}.")
    return n


def _txt(v, campo, maximo=200, obligatorio=False):
    s = " ".join(str(v or "").split()) if maximo <= 200 else str(v or "").strip()
    if obligatorio and not s:
        raise ValueError(f"Falta {campo}.")
    if len(s) > maximo:
        raise ValueError(f"{campo[0].upper() + campo[1:]} es demasiado largo (máximo {maximo} caracteres).")
    return s


def _motivo(v):
    s = _txt(v, "el motivo", 300)
    if len(s) < 3:
        raise ValueError("Escribí el motivo del cambio (queda en la auditoría).")
    return s


def _seg(inicio, fin, hasta=None):
    a = dt.datetime.fromisoformat(inicio)
    b = dt.datetime.fromisoformat(fin) if fin else (hasta or ahora())
    return max(0, int((b - a).total_seconds()))


def es_admin(u):
    return bool(u) and can(u["role"], "crono_admin")


def ve_valores(u):
    return bool(u) and can(u["role"], "crono_valores")


def _nombres(con):
    return {r["email"]: r["name"] for r in con.execute("SELECT email,name FROM users")}


def _aud(con, u, accion, entidad, entidad_id=None, persona=None, antes=None, despues=None, motivo="",
         grupo_id=None, proyecto_id=None, tarea_id=None):
    con.execute("INSERT INTO cr_auditoria(en,por,accion,entidad,entidad_id,persona,grupo_id,proyecto_id,tarea_id,antes,despues,motivo)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (_iso(ahora()), u["email"] if isinstance(u, dict) else u, accion, entidad, entidad_id, persona, grupo_id,
                 proyecto_id, tarea_id, json.dumps(antes, ensure_ascii=False) if antes is not None else None,
                 json.dumps(despues, ensure_ascii=False) if despues is not None else None, motivo or ""))


def _req(u):
    require(u, "crono")


# ------------------------------------------------------------------ acceso a grupos / proyectos / tareas
def _grupo(con, gid):
    g = con.execute("SELECT * FROM cr_grupos WHERE id=?", (gid,)).fetchone()
    if not g:
        raise LookupError("No existe ese grupo de trabajo.")
    return g


def _proyecto(con, pid):
    p = con.execute("SELECT * FROM cr_proyectos WHERE id=?", (pid,)).fetchone()
    if not p:
        raise LookupError("No existe ese proyecto.")
    return p


def _tarea(con, tid):
    t = con.execute("SELECT t.*, p.grupo_id, p.nombre AS proyecto, p.estado AS proyecto_estado, p.mes FROM cr_tareas t "
                    "JOIN cr_proyectos p ON p.id=t.proyecto_id WHERE t.id=?", (tid,)).fetchone()
    if not t:
        raise LookupError("No existe esa tarea.")
    return t


def _miembro(con, gid, email):
    return con.execute("SELECT * FROM cr_miembros WHERE grupo_id=? AND email=?", (gid, email)).fetchone()


def _ver_grupo(con, u, gid):
    """Puede ver/usar el grupo: Gerencia/Sistemas o un miembro."""
    if es_admin(u) or _miembro(con, gid, u["email"]):
        return
    raise PermissionDenied("No sos miembro de ese grupo de trabajo.")


def _es_lider(con, gid, email):
    m = _miembro(con, gid, email)
    return bool(m and m["lider"])


def _gestiona_grupo(con, u, gid):
    """Puede sumar o quitar colaboradores: Gerencia/Sistemas o un líder del grupo."""
    if es_admin(u) or _es_lider(con, gid, u["email"]):
        return
    raise PermissionDenied("Solo Gerencia, Sistemas o un líder del grupo pueden cambiar sus miembros.")


def _grupos_de(con, u):
    if es_admin(u):
        return [r["id"] for r in con.execute("SELECT id FROM cr_grupos")]
    return [r["grupo_id"] for r in con.execute("SELECT grupo_id FROM cr_miembros WHERE email=?", (u["email"],))]


def _personas_crono(con):
    """{correo: nombre} de las personas que pueden usar Cronos (activas; nunca el usuario de servicio de n8n)."""
    return {r["email"]: r["name"] for r in con.execute("SELECT email, name, role FROM users WHERE active=1 ORDER BY name")
            if r["role"] != SERVICE_ROLE and can(r["role"], "crono")}


def _usuario_crono(con, email):
    r = con.execute("SELECT * FROM users WHERE email=?", (str(email or "").strip().lower(),)).fetchone()
    if not r or not r["active"]:
        raise ValueError("Esa persona no existe o está desactivada.")
    if r["role"] == SERVICE_ROLE or not can(r["role"], "crono"):
        raise ValueError("Ese usuario no puede registrar tiempos.")
    return r


# ------------------------------------------------------------------ cronómetro corriendo
def _corriendo(con, email):
    return con.execute("SELECT r.*, t.titulo, t.proyecto_id, p.nombre AS proyecto, p.grupo_id, g.nombre AS grupo "
                       "FROM cr_registros r JOIN cr_tareas t ON t.id=r.tarea_id JOIN cr_proyectos p ON p.id=t.proyecto_id "
                       "JOIN cr_grupos g ON g.id=p.grupo_id WHERE r.email=? AND r.fin IS NULL AND r.eliminado=0",
                       (email,)).fetchone()


def _cerrar(con, reg, por, motivo_auto=None, cuando=None):
    """Cierra (pausa) un registro que estaba corriendo."""
    fin = cuando or ahora()
    inicio = dt.datetime.fromisoformat(reg["inicio"])
    if fin < inicio:
        fin = inicio
    con.execute("UPDATE cr_registros SET fin=? WHERE id=? AND fin IS NULL", (_iso(fin), reg["id"]))
    if motivo_auto:      # lo pausó otra persona o una regla: queda en la auditoría
        _aud(con, por, "Pausó el cronómetro de otra persona" if (por["email"] if isinstance(por, dict) else por) != reg["email"]
             else "Cronómetro pausado automáticamente", "registro", reg["id"], reg["email"],
             {"inicio": reg["inicio"], "fin": None}, {"inicio": reg["inicio"], "fin": _iso(fin)}, motivo_auto,
             tarea_id=reg["tarea_id"])
    return _seg(reg["inicio"], _iso(fin))


def _cerrar_en_tarea(con, tid, por, motivo, solo_email=None):
    q = "SELECT * FROM cr_registros WHERE tarea_id=? AND fin IS NULL AND eliminado=0"
    args = [tid]
    if solo_email:
        q += " AND email=?"
        args.append(solo_email)
    for r in con.execute(q, args).fetchall():
        _cerrar(con, r, por, motivo)


def _corriendo_dict(con, r, nombres=None):
    if not r:
        return None
    total = con.execute("SELECT inicio, fin FROM cr_registros WHERE tarea_id=? AND email=? AND eliminado=0",
                        (r["tarea_id"], r["email"])).fetchall()
    previo = sum(_seg(x["inicio"], x["fin"]) for x in total if x["fin"])
    seg = _seg(r["inicio"], None)
    return {"registro": r["id"], "tarea_id": r["tarea_id"], "tarea": r["titulo"], "proyecto_id": r["proyecto_id"],
            "proyecto": r["proyecto"], "grupo_id": r["grupo_id"], "grupo": r["grupo"], "email": r["email"],
            "nombre": (nombres or {}).get(r["email"], r["email"]), "desde": r["inicio"], "segundos": seg,
            "acumulado_previo": previo, "largo": seg >= aviso_horas() * 3600}


# ------------------------------------------------------------------ permisos de edición de tiempos
def _permiso_vigente(con, email):
    p = con.execute("SELECT * FROM cr_permisos WHERE email=?", (email,)).fetchone()
    if not p:
        return None
    if p["hasta"] and p["hasta"] < dt.date.today().isoformat():
        return None
    return dict(p)


def _puede_corregir(con, u, dueno):
    if es_admin(u):
        return
    if dueno == u["email"] and _permiso_vigente(con, u["email"]):
        return
    if dueno == u["email"]:
        raise PermissionDenied("Para corregir tus tiempos necesitás permiso de Gerencia o Sistemas. Pediselo y avisá qué hay que corregir.")
    raise PermissionDenied("Solo Gerencia o Sistemas pueden corregir los tiempos de otra persona.")


# ================================================================== resumen («Mi tablero»)
def resumen(u):
    _req(u)
    con = connect()
    try:
        nombres = _nombres(con)
        mio = _corriendo_dict(con, _corriendo(con, u["email"]), nombres)
        hoy = dt.date.today()
        lunes = hoy - dt.timedelta(days=hoy.weekday())
        mes = hoy.replace(day=1)
        regs = con.execute("SELECT inicio, fin FROM cr_registros WHERE email=? AND eliminado=0 AND inicio>=?",
                           (u["email"], mes.isoformat() if mes < lunes else lunes.isoformat())).fetchall()
        tot = {"hoy": 0, "semana": 0, "mes": 0}
        for r in regs:
            s, d = _seg(r["inicio"], r["fin"]), r["inicio"][:10]
            if d == hoy.isoformat():
                tot["hoy"] += s
            if d >= lunes.isoformat():
                tot["semana"] += s
            if d >= mes.isoformat():
                tot["mes"] += s
        grupos = _grupos_de(con, u)
        from . import cronos_fijas as F
        for gid in grupos:                                  # el primer ingreso del mes arma las tareas mensuales
            F.asegurar_mes(con, gid)
        con.commit()
        tareas = []
        for t in con.execute("SELECT t.*, p.nombre AS proyecto, p.grupo_id, p.mes, g.nombre AS grupo FROM cr_tareas t "
                             "JOIN cr_proyectos p ON p.id=t.proyecto_id JOIN cr_grupos g ON g.id=p.grupo_id "
                             "WHERE t.responsable=? AND t.estado NOT IN ('completada','cancelada') AND g.archivado=0 "
                             "ORDER BY CASE t.prioridad WHEN 'urgente' THEN 0 WHEN 'alta' THEN 1 WHEN 'media' THEN 2 ELSE 3 END, "
                             "COALESCE(t.vence,'9999'), t.id", (u["email"],)):
            tareas.append(_tarea_corta(con, t, nombres, u["email"]))
        derivadas = [dict(r) | {"de_nombre": nombres.get(r["de"], r["de"] or "—"), "por_nombre": nombres.get(r["por"], r["por"])}
                     for r in con.execute("SELECT d.*, t.titulo, t.proyecto_id, p.nombre AS proyecto FROM cr_derivaciones d "
                                          "JOIN cr_tareas t ON t.id=d.tarea_id JOIN cr_proyectos p ON p.id=t.proyecto_id "
                                          "WHERE d.para=? AND d.por<>? AND d.por<>? AND d.en>=? ORDER BY d.id DESC LIMIT 10",
                                          (u["email"], u["email"], "Portal (automático)", _iso(ahora() - dt.timedelta(days=7))))]
        out = {"corriendo": mio, "totales": tot, "tareas": tareas, "derivadas": derivadas, "grupos": len(grupos),
               "puede_corregir": es_admin(u) or bool(_permiso_vigente(con, u["email"])),
               "permiso": _permiso_vigente(con, u["email"]), "aviso_horas": aviso_horas(),
               "admin": es_admin(u), "valores": ve_valores(u), "moneda": moneda(),
               "meses": F.resumen_meses(con, u, [r["grupo_id"] for r in con.execute(
                   "SELECT grupo_id FROM cr_miembros WHERE email=?", (u["email"],))])}
        if es_admin(u):
            out["equipo_corriendo"] = [_corriendo_dict(con, r, nombres) for r in con.execute(
                "SELECT r.*, t.titulo, t.proyecto_id, p.nombre AS proyecto, p.grupo_id, g.nombre AS grupo FROM cr_registros r "
                "JOIN cr_tareas t ON t.id=r.tarea_id JOIN cr_proyectos p ON p.id=t.proyecto_id JOIN cr_grupos g ON g.id=p.grupo_id "
                "WHERE r.fin IS NULL AND r.eliminado=0 ORDER BY r.inicio")]
        return out
    finally:
        con.close()


def _tarea_corta(con, t, nombres, email=None):
    regs = con.execute("SELECT email, inicio, fin FROM cr_registros WHERE tarea_id=? AND eliminado=0", (t["id"],)).fetchall()
    total = sum(_seg(r["inicio"], r["fin"]) for r in regs)
    mio = sum(_seg(r["inicio"], r["fin"]) for r in regs if r["email"] == email) if email else None
    corriendo = [r["email"] for r in regs if not r["fin"]]
    keys = t.keys()
    return {"id": t["id"], "titulo": t["titulo"], "estado": t["estado"], "prioridad": t["prioridad"],
            "responsable": t["responsable"], "responsable_nombre": nombres.get(t["responsable"], t["responsable"] or ""),
            "vence": t["vence"], "estimado_h": t["estimado_h"], "segundos": total, "mios": mio,
            "corriendo": [{"email": e, "nombre": nombres.get(e, e)} for e in corriendo],
            "proyecto_id": t["proyecto_id"], "proyecto": t["proyecto"] if "proyecto" in keys else None,
            "grupo_id": t["grupo_id"] if "grupo_id" in keys else None, "grupo": t["grupo"] if "grupo" in keys else None,
            "descripcion": t["descripcion"], "actualizado_en": t["actualizado_en"],
            "mes": t["mes"] if "mes" in keys else None}


# ================================================================== grupos
def listar_grupos(u, incluir_archivados=False):
    _req(u)
    con = connect()
    try:
        ids = set(_grupos_de(con, u))
        nombres = _nombres(con)
        out = []
        for g in con.execute("SELECT * FROM cr_grupos ORDER BY archivado, nombre"):
            if g["id"] not in ids or (g["archivado"] and not incluir_archivados):
                continue
            miembros = con.execute("SELECT email, lider FROM cr_miembros WHERE grupo_id=?", (g["id"],)).fetchall()
            pr = con.execute("SELECT estado, COUNT(*) n FROM cr_proyectos WHERE grupo_id=? AND mes IS NULL GROUP BY estado", (g["id"],)).fetchall()
            abiertos = sum(r["n"] for r in pr if r["estado"] not in PROYECTO_CERRADO)
            seg = sum(_seg(r["inicio"], r["fin"]) for r in con.execute(
                "SELECT r.inicio, r.fin FROM cr_registros r JOIN cr_tareas t ON t.id=r.tarea_id JOIN cr_proyectos p ON p.id=t.proyecto_id "
                "WHERE p.grupo_id=? AND r.eliminado=0", (g["id"],)))
            out.append({"id": g["id"], "nombre": g["nombre"], "descripcion": g["descripcion"], "archivado": bool(g["archivado"]),
                        "miembros": len(miembros), "lideres": [nombres.get(m["email"], m["email"]) for m in miembros if m["lider"]],
                        "proyectos_abiertos": abiertos, "proyectos": sum(r["n"] for r in pr), "segundos": seg,
                        "soy_lider": any(m["email"] == u["email"] and m["lider"] for m in miembros),
                        "mensuales": con.execute("SELECT COUNT(*) FROM cr_plantillas WHERE grupo_id=? AND tipo='mensual' AND activa=1",
                                                 (g["id"],)).fetchone()[0]})
        return out
    finally:
        con.close()


def crear_grupo(u, nombre, descripcion=""):
    require(u, "crono_admin")
    nombre = _txt(nombre, "el nombre del grupo", 80, True)
    descripcion = _txt(descripcion, "la descripción", 500)
    con = connect()
    try:
        if con.execute("SELECT 1 FROM cr_grupos WHERE nombre=? COLLATE NOCASE", (nombre,)).fetchone():
            raise ValueError("Ya existe un grupo con ese nombre.")
        cur = con.execute("INSERT INTO cr_grupos(nombre,descripcion,creado_por,creado_en) VALUES(?,?,?,?)",
                          (nombre, descripcion, u["email"], _iso(ahora())))
        gid = cur.lastrowid
        _aud(con, u, "Creó el grupo", "grupo", gid, despues={"nombre": nombre, "descripcion": descripcion}, grupo_id=gid)
        con.commit()
        return {"id": gid, "nombre": nombre}
    finally:
        con.close()


def editar_grupo(u, gid, datos):
    require(u, "crono_admin")
    con = connect()
    try:
        g = _grupo(con, gid)
        antes, despues = {}, {}
        if "nombre" in datos:
            n = _txt(datos["nombre"], "el nombre del grupo", 80, True)
            if n != g["nombre"]:
                if con.execute("SELECT 1 FROM cr_grupos WHERE nombre=? COLLATE NOCASE AND id<>?", (n, gid)).fetchone():
                    raise ValueError("Ya existe un grupo con ese nombre.")
                antes["nombre"], despues["nombre"] = g["nombre"], n
        if "descripcion" in datos:
            d = _txt(datos["descripcion"], "la descripción", 500)
            if d != g["descripcion"]:
                antes["descripcion"], despues["descripcion"] = g["descripcion"], d
        if "archivado" in datos:
            a = 1 if datos["archivado"] else 0
            if a != g["archivado"]:
                antes["archivado"], despues["archivado"] = bool(g["archivado"]), bool(a)
                if a:        # archivar: se pausan los cronómetros que estén corriendo en sus tareas
                    for r in con.execute("SELECT r.* FROM cr_registros r JOIN cr_tareas t ON t.id=r.tarea_id JOIN cr_proyectos p "
                                         "ON p.id=t.proyecto_id WHERE p.grupo_id=? AND r.fin IS NULL AND r.eliminado=0", (gid,)).fetchall():
                        _cerrar(con, r, u, "Se archivó el grupo")
        if not despues:
            return {"ok": True, "sin_cambios": True}
        sets = ", ".join(f"{k}=?" for k in despues)
        con.execute(f"UPDATE cr_grupos SET {sets} WHERE id=?", (*[int(v) if isinstance(v, bool) else v for v in despues.values()], gid))
        _aud(con, u, "Editó el grupo", "grupo", gid, antes=antes, despues=despues, grupo_id=gid)
        con.commit()
        return {"ok": True}
    finally:
        con.close()


def obtener_grupo(u, gid):
    _req(u)
    con = connect()
    try:
        g = _grupo(con, gid)
        _ver_grupo(con, u, gid)
        nombres = _nombres(con)
        roles = {r["email"]: r["role"] for r in con.execute("SELECT email, role FROM users")}
        seg_por = {}
        for r in con.execute("SELECT r.email, r.inicio, r.fin FROM cr_registros r JOIN cr_tareas t ON t.id=r.tarea_id "
                             "JOIN cr_proyectos p ON p.id=t.proyecto_id WHERE p.grupo_id=? AND r.eliminado=0", (gid,)):
            seg_por[r["email"]] = seg_por.get(r["email"], 0) + _seg(r["inicio"], r["fin"])
        miembros = [{"email": m["email"], "nombre": nombres.get(m["email"], m["email"]), "area": roles.get(m["email"], ""),
                     "lider": bool(m["lider"]), "segundos": seg_por.get(m["email"], 0),
                     "abiertas": con.execute("SELECT COUNT(*) FROM cr_tareas t JOIN cr_proyectos p ON p.id=t.proyecto_id WHERE "
                                             "p.grupo_id=? AND t.responsable=? AND t.estado NOT IN ('completada','cancelada')",
                                             (gid, m["email"])).fetchone()[0]}
                    for m in con.execute("SELECT * FROM cr_miembros WHERE grupo_id=? ORDER BY lider DESC, email", (gid,))]
        from . import cronos_fijas as F
        if not g["archivado"]:
            F.asegurar_mes(con, gid)
            con.commit()
        proyectos = [_proyecto_corto(con, p, nombres) for p in con.execute(
            "SELECT * FROM cr_proyectos WHERE grupo_id=? AND mes IS NULL ORDER BY CASE WHEN estado IN ('completado','cancelado') THEN 1 ELSE 0 END, "
            "COALESCE(vence,'9999'), id DESC", (gid,))]
        mes = F.resumen_meses(con, u, [gid])
        return {"id": g["id"], "nombre": g["nombre"], "descripcion": g["descripcion"], "archivado": bool(g["archivado"]),
                "candidatos": [{"email": e, "nombre": n} for e, n in _personas_crono(con).items()],
                "creado_por": nombres.get(g["creado_por"], g["creado_por"]), "creado_en": g["creado_en"],
                "miembros": miembros, "proyectos": proyectos,
                "fijas_proyecto": F.listar_fijas(con, gid, "proyecto", nombres),
                "mensuales": len(F.listar_fijas(con, gid, "mensual", nombres)), "mes": mes[0] if mes else None,
                "puede_fijas": es_admin(u) or bool(_miembro(con, gid, u["email"])),
                "puede_gestionar": es_admin(u) or _es_lider(con, gid, u["email"]), "admin": es_admin(u)}
    finally:
        con.close()


def _proyecto_corto(con, p, nombres):
    tareas = con.execute("SELECT estado, COUNT(*) n FROM cr_tareas WHERE proyecto_id=? GROUP BY estado", (p["id"],)).fetchall()
    seg = sum(_seg(r["inicio"], r["fin"]) for r in con.execute(
        "SELECT r.inicio, r.fin FROM cr_registros r JOIN cr_tareas t ON t.id=r.tarea_id WHERE t.proyecto_id=? AND r.eliminado=0", (p["id"],)))
    total = sum(r["n"] for r in tareas)
    hechas = sum(r["n"] for r in tareas if r["estado"] in TAREA_CERRADA)
    return {"id": p["id"], "nombre": p["nombre"], "cliente": p["cliente"], "estado": p["estado"], "vence": p["vence"],
            "tareas": total, "tareas_cerradas": hechas, "segundos": seg,
            "por_estado": {r["estado"]: r["n"] for r in tareas}, "creado_por": nombres.get(p["creado_por"], p["creado_por"])}


def agregar_miembro(u, gid, email, lider=False):
    _req(u)
    con = connect()
    try:
        _grupo(con, gid)
        _gestiona_grupo(con, u, gid)
        r = _usuario_crono(con, email)
        email = r["email"]
        lider = bool(lider)
        if lider and not es_admin(u):
            raise PermissionDenied("Solo Gerencia o Sistemas nombran líderes de grupo.")
        m = _miembro(con, gid, email)
        if m:
            if bool(m["lider"]) == lider:
                raise ValueError("Esa persona ya es miembro del grupo.")
            if not es_admin(u):
                raise PermissionDenied("Solo Gerencia o Sistemas nombran o sacan líderes de grupo.")
            con.execute("UPDATE cr_miembros SET lider=? WHERE grupo_id=? AND email=?", (int(lider), gid, email))
            _aud(con, u, "Nombró líder" if lider else "Sacó el rol de líder", "miembro", None, email,
                 {"lider": bool(m["lider"])}, {"lider": lider}, grupo_id=gid)
        else:
            con.execute("INSERT INTO cr_miembros(grupo_id,email,lider,agregado_por,agregado_en) VALUES(?,?,?,?,?)",
                        (gid, email, int(lider), u["email"], _iso(ahora())))
            _aud(con, u, "Sumó un colaborador", "miembro", None, email, despues={"lider": lider}, grupo_id=gid)
        con.commit()
        return {"ok": True}
    finally:
        con.close()


def quitar_miembro(u, gid, email):
    _req(u)
    email = str(email or "").strip().lower()
    con = connect()
    try:
        _grupo(con, gid)
        _gestiona_grupo(con, u, gid)
        m = _miembro(con, gid, email)
        if not m:
            raise LookupError("Esa persona no es miembro del grupo.")
        if m["lider"] and not es_admin(u):
            raise PermissionDenied("A un líder lo saca Gerencia o Sistemas.")
        # cronómetros corriendo de esa persona en tareas del grupo: se pausan
        for r in con.execute("SELECT r.* FROM cr_registros r JOIN cr_tareas t ON t.id=r.tarea_id JOIN cr_proyectos p ON p.id=t.proyecto_id "
                             "WHERE p.grupo_id=? AND r.email=? AND r.fin IS NULL AND r.eliminado=0", (gid, email)).fetchall():
            _cerrar(con, r, u, "Se quitó a la persona del grupo")
        # sus tareas abiertas quedan sin responsable (para que alguien las tome)
        libres = con.execute("SELECT t.id FROM cr_tareas t JOIN cr_proyectos p ON p.id=t.proyecto_id WHERE p.grupo_id=? AND t.responsable=? "
                             "AND t.estado NOT IN ('completada','cancelada')", (gid, email)).fetchall()
        for t in libres:
            con.execute("UPDATE cr_tareas SET responsable=NULL, actualizado_en=? WHERE id=?", (_iso(ahora()), t["id"]))
        con.execute("UPDATE cr_plantillas SET responsable=NULL WHERE grupo_id=? AND responsable=?", (gid, email))
        con.execute("DELETE FROM cr_miembros WHERE grupo_id=? AND email=?", (gid, email))
        _aud(con, u, "Quitó un colaborador", "miembro", None, email, antes={"lider": bool(m["lider"])},
             despues={"tareas_liberadas": len(libres)}, grupo_id=gid)
        con.commit()
        return {"ok": True, "tareas_liberadas": len(libres)}
    finally:
        con.close()


# ================================================================== proyectos
def _check_tarifa(u, v):
    t = _num(v, "la tarifa de facturación")
    if t is not None and not ve_valores(u):
        raise PermissionDenied("La tarifa de facturación la cargan Gerencia o Sistemas.")
    return t


def crear_proyecto(u, gid, nombre, descripcion="", cliente="", vence=None, tarifa=None, con_fijas=True):
    _req(u)
    nombre = _txt(nombre, "el nombre del proyecto", 120, True)
    descripcion = _txt(descripcion, "la descripción", 2000)
    cliente = _txt(cliente, "el cliente", 120)
    vence = _parse_date(vence, "fecha de entrega")
    tarifa = _check_tarifa(u, tarifa)
    con = connect()
    try:
        g = _grupo(con, gid)
        _ver_grupo(con, u, gid)
        if g["archivado"]:
            raise ValueError("El grupo está archivado.")
        t = _iso(ahora())
        cur = con.execute("INSERT INTO cr_proyectos(grupo_id,nombre,descripcion,cliente,estado,vence,tarifa,creado_por,creado_en,actualizado_en) "
                          "VALUES(?,?,?,?,?,?,?,?,?,?)", (gid, nombre, descripcion, cliente, "planificado",
                                                          vence.isoformat() if vence else None, tarifa, u["email"], t, t))
        pid = cur.lastrowid
        _aud(con, u, "Creó el proyecto", "proyecto", pid, despues={"nombre": nombre, "cliente": cliente,
             "vence": vence.isoformat() if vence else None}, grupo_id=gid, proyecto_id=pid)
        fijas = 0
        if con_fijas:                                     # las tareas que siempre lleva un proyecto de este grupo
            from . import cronos_fijas as F
            fijas = F.copiar_fijas_proyecto(con, gid, pid, t)
            if fijas:
                _aud(con, u, "Cargó las tareas fijas", "proyecto", pid, despues={"tareas": fijas}, grupo_id=gid, proyecto_id=pid)
        con.commit()
        return {"id": pid, "nombre": nombre, "tareas_fijas": fijas}
    finally:
        con.close()


def obtener_proyecto(u, pid):
    _req(u)
    con = connect()
    try:
        p = _proyecto(con, pid)
        _ver_grupo(con, u, p["grupo_id"])
        g = _grupo(con, p["grupo_id"])
        nombres = _nombres(con)
        tareas = [_tarea_corta(con, t, nombres, u["email"]) for t in con.execute(
            "SELECT * FROM cr_tareas WHERE proyecto_id=? ORDER BY CASE estado WHEN 'en_proceso' THEN 0 WHEN 'pendiente' THEN 1 "
            "WHEN 'en_espera' THEN 2 WHEN 'en_revision' THEN 3 WHEN 'completada' THEN 4 ELSE 5 END, "
            "CASE prioridad WHEN 'urgente' THEN 0 WHEN 'alta' THEN 1 WHEN 'media' THEN 2 ELSE 3 END, COALESCE(vence,'9999'), id", (pid,))]
        regs = con.execute("SELECT r.email, r.inicio, r.fin FROM cr_registros r JOIN cr_tareas t ON t.id=r.tarea_id "
                           "WHERE t.proyecto_id=? AND r.eliminado=0", (pid,)).fetchall()
        por_persona = {}
        for r in regs:
            por_persona[r["email"]] = por_persona.get(r["email"], 0) + _seg(r["inicio"], r["fin"])
        valores = _ValorHora(con) if ve_valores(u) else None
        personas = []
        for e, s in sorted(por_persona.items(), key=lambda x: -x[1]):
            d = {"email": e, "nombre": nombres.get(e, e), "segundos": s}
            if valores:
                d["importe"] = round(sum(_seg(r["inicio"], r["fin"]) / 3600 * valores.en(e, r["inicio"][:10])
                                         for r in regs if r["email"] == e), 2)
            personas.append(d)
        miembros = [{"email": m["email"], "nombre": nombres.get(m["email"], m["email"])}
                    for m in con.execute("SELECT email FROM cr_miembros WHERE grupo_id=? ORDER BY email", (p["grupo_id"],))]
        out = {"id": p["id"], "nombre": p["nombre"], "descripcion": p["descripcion"], "cliente": p["cliente"], "estado": p["estado"],
               "vence": p["vence"], "grupo_id": g["id"], "grupo": g["nombre"], "grupo_archivado": bool(g["archivado"]),
               "creado_por": nombres.get(p["creado_por"], p["creado_por"]), "creado_en": p["creado_en"],
               "actualizado_en": p["actualizado_en"], "tareas": tareas, "personas": personas, "miembros": miembros,
               "segundos": sum(por_persona.values()), "soy_miembro": bool(_miembro(con, p["grupo_id"], u["email"])),
               "admin": es_admin(u), "mes": p["mes"]}
        if ve_valores(u):
            out["tarifa"] = p["tarifa"]
            out["importe"] = round(sum(x.get("importe", 0) for x in personas), 2)
            out["facturacion"] = round(sum(_seg(r["inicio"], r["fin"]) / 3600 * (p["tarifa"] if p["tarifa"] is not None
                                           else valores.en(r["email"], r["inicio"][:10])) for r in regs), 2)
        return out
    finally:
        con.close()


def editar_proyecto(u, pid, datos):
    _req(u)
    con = connect()
    try:
        p = _proyecto(con, pid)
        _ver_grupo(con, u, p["grupo_id"])
        antes, despues = {}, {}

        def cambio(campo, valor):
            if valor != p[campo]:
                antes[campo], despues[campo] = p[campo], valor

        if "nombre" in datos:
            cambio("nombre", _txt(datos["nombre"], "el nombre del proyecto", 120, True))
        if "descripcion" in datos:
            cambio("descripcion", _txt(datos["descripcion"], "la descripción", 2000))
        if "cliente" in datos:
            cambio("cliente", _txt(datos["cliente"], "el cliente", 120))
        if "vence" in datos:
            v = _parse_date(datos["vence"], "fecha de entrega")
            cambio("vence", v.isoformat() if v else None)
        if "tarifa" in datos:
            cambio("tarifa", _check_tarifa(u, datos["tarifa"]))
        if "estado" in datos:
            e = str(datos["estado"] or "")
            if e not in ESTADOS_PROYECTO:
                raise ValueError("Estado de proyecto inválido.")
            cambio("estado", e)
        if not despues:
            return {"ok": True, "sin_cambios": True}
        if despues.get("estado") in PROYECTO_CERRADO:
            for t in con.execute("SELECT id FROM cr_tareas WHERE proyecto_id=?", (pid,)).fetchall():
                _cerrar_en_tarea(con, t["id"], u, f"El proyecto pasó a «{ESTADOS_PROYECTO[despues['estado']]}»")
        sets = ", ".join(f"{k}=?" for k in despues)
        con.execute(f"UPDATE cr_proyectos SET {sets}, actualizado_en=? WHERE id=?", (*despues.values(), _iso(ahora()), pid))
        accion = "Cambió el estado del proyecto" if list(despues) == ["estado"] else "Editó el proyecto"
        _aud(con, u, accion, "proyecto", pid, antes=antes, despues=despues, grupo_id=p["grupo_id"], proyecto_id=pid,
             motivo=_txt(datos.get("motivo", ""), "el comentario", 300))
        con.commit()
        abiertas = con.execute("SELECT COUNT(*) FROM cr_tareas WHERE proyecto_id=? AND estado NOT IN ('completada','cancelada')",
                               (pid,)).fetchone()[0]
        return {"ok": True, "tareas_abiertas": abiertas if despues.get("estado") in PROYECTO_CERRADO else 0}
    finally:
        con.close()


# ================================================================== tareas
def crear_tarea(u, pid, titulo, descripcion="", responsable=None, vence=None, prioridad="media", estimado_h=None):
    _req(u)
    titulo = _txt(titulo, "el título de la tarea", 160, True)
    descripcion = _txt(descripcion, "la descripción", 4000)
    vence = _parse_date(vence, "fecha de entrega")
    prioridad = prioridad or "media"
    if prioridad not in PRIORIDADES:
        raise ValueError("Prioridad inválida.")
    estimado = _num(estimado_h, "la estimación en horas")
    con = connect()
    try:
        p = _proyecto(con, pid)
        _ver_grupo(con, u, p["grupo_id"])
        if p["estado"] in PROYECTO_CERRADO:
            raise ValueError(f"El proyecto está {ESTADOS_PROYECTO[p['estado']].lower()}: para sumarle tareas, primero cambiale el estado.")
        resp = None
        if responsable:
            resp = str(responsable).strip().lower()
            if not _miembro(con, p["grupo_id"], resp):
                raise ValueError("El responsable tiene que ser miembro del grupo.")
        t = _iso(ahora())
        cur = con.execute("INSERT INTO cr_tareas(proyecto_id,titulo,descripcion,estado,prioridad,responsable,vence,estimado_h,creado_por,"
                          "creado_en,actualizado_en) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                          (pid, titulo, descripcion, "pendiente", prioridad, resp, vence.isoformat() if vence else None, estimado,
                           u["email"], t, t))
        tid = cur.lastrowid
        if resp:
            con.execute("INSERT INTO cr_derivaciones(tarea_id,de,para,por,en,nota) VALUES(?,?,?,?,?,?)",
                        (tid, None, resp, u["email"], t, "Asignada al crear la tarea"))
        _aud(con, u, "Creó la tarea", "tarea", tid, resp, despues={"titulo": titulo, "responsable": resp, "prioridad": prioridad,
             "vence": vence.isoformat() if vence else None, "estimado_h": estimado}, grupo_id=p["grupo_id"], proyecto_id=pid, tarea_id=tid)
        con.commit()
        return {"id": tid, "titulo": titulo}
    finally:
        con.close()


def obtener_tarea(u, tid):
    _req(u)
    con = connect()
    try:
        t = _tarea(con, tid)
        _ver_grupo(con, u, t["grupo_id"])
        nombres = _nombres(con)
        d = _tarea_corta(con, t, nombres, u["email"])
        g = _grupo(con, t["grupo_id"])
        valores = _ValorHora(con) if ve_valores(u) else None
        mostrar_borrados = es_admin(u)
        regs = []
        for r in con.execute("SELECT * FROM cr_registros WHERE tarea_id=? ORDER BY inicio DESC", (tid,)):
            if r["eliminado"] and not (mostrar_borrados or r["email"] == u["email"]):
                continue
            x = {"id": r["id"], "email": r["email"], "nombre": nombres.get(r["email"], r["email"]), "inicio": r["inicio"],
                 "fin": r["fin"], "segundos": _seg(r["inicio"], r["fin"]), "nota": r["nota"], "origen": r["origen"],
                 "editado": bool(r["editado"]), "eliminado": bool(r["eliminado"]),
                 "puede_corregir": not r["eliminado"] and (es_admin(u) or (r["email"] == u["email"] and bool(_permiso_vigente(con, u["email"]))))}
            if valores:
                x["importe"] = round(x["segundos"] / 3600 * valores.en(r["email"], r["inicio"][:10]), 2)
            regs.append(x)
        der = [dict(r) | {"de_nombre": nombres.get(r["de"], r["de"] or "—"), "para_nombre": nombres.get(r["para"], r["para"]),
                          "por_nombre": nombres.get(r["por"], r["por"])}
               for r in con.execute("SELECT * FROM cr_derivaciones WHERE tarea_id=? ORDER BY id DESC", (tid,))]
        act = [_aud_dict(r, nombres) for r in con.execute("SELECT * FROM cr_auditoria WHERE tarea_id=? ORDER BY id DESC LIMIT 100", (tid,))]
        miembros = [{"email": m["email"], "nombre": nombres.get(m["email"], m["email"])}
                    for m in con.execute("SELECT email FROM cr_miembros WHERE grupo_id=? ORDER BY email", (t["grupo_id"],))]
        es_miembro = bool(_miembro(con, t["grupo_id"], u["email"]))
        d.update({"proyecto": t["proyecto"], "proyecto_estado": t["proyecto_estado"], "grupo_id": g["id"], "grupo": g["nombre"],
                  "creado_por": nombres.get(t["creado_por"], t["creado_por"]), "creado_en": t["creado_en"],
                  "registros": regs, "derivaciones": der, "actividad": act, "miembros": miembros,
                  "puede_derivar": _puede_derivar(con, u, t), "puede_cargar": es_admin(u) or (es_miembro and bool(_permiso_vigente(con, u["email"]))),
                  "puede_cronometrar": es_miembro and t["estado"] not in TAREA_CERRADA and t["proyecto_estado"] not in PROYECTO_CERRADO and not g["archivado"],
                  "admin": es_admin(u)})
        if valores:
            d["importe"] = round(sum(x.get("importe", 0) for x in regs if not x["eliminado"]), 2)
        return d
    finally:
        con.close()


def _puede_derivar(con, u, t):
    if es_admin(u) or _es_lider(con, t["grupo_id"], u["email"]):
        return True
    if not _miembro(con, t["grupo_id"], u["email"]):
        return False
    return t["responsable"] in (None, u["email"])           # la suya, o una sin responsable (la puede tomar)


def editar_tarea(u, tid, datos):
    _req(u)
    con = connect()
    try:
        t = _tarea(con, tid)
        _ver_grupo(con, u, t["grupo_id"])
        antes, despues = {}, {}

        def cambio(campo, valor):
            if valor != t[campo]:
                antes[campo], despues[campo] = t[campo], valor

        if "titulo" in datos:
            cambio("titulo", _txt(datos["titulo"], "el título de la tarea", 160, True))
        if "descripcion" in datos:
            cambio("descripcion", _txt(datos["descripcion"], "la descripción", 4000))
        if "vence" in datos:
            v = _parse_date(datos["vence"], "fecha de entrega")
            cambio("vence", v.isoformat() if v else None)
        if "prioridad" in datos:
            if datos["prioridad"] not in PRIORIDADES:
                raise ValueError("Prioridad inválida.")
            cambio("prioridad", datos["prioridad"])
        if "estimado_h" in datos:
            cambio("estimado_h", _num(datos["estimado_h"], "la estimación en horas"))
        if "estado" in datos:
            e = str(datos["estado"] or "")
            if e not in ESTADOS_TAREA:
                raise ValueError("Estado de tarea inválido.")
            if e not in TAREA_CERRADA and t["proyecto_estado"] in PROYECTO_CERRADO:
                raise ValueError("El proyecto está cerrado: cambiá primero el estado del proyecto para reabrir la tarea.")
            cambio("estado", e)
        if not despues:
            return {"ok": True, "sin_cambios": True}
        if despues.get("estado") in TAREA_CERRADA | {"en_espera", "en_revision"}:
            _cerrar_en_tarea(con, tid, u, f"La tarea pasó a «{ESTADOS_TAREA[despues['estado']]}»")
        sets = ", ".join(f"{k}=?" for k in despues)
        con.execute(f"UPDATE cr_tareas SET {sets}, actualizado_en=? WHERE id=?", (*despues.values(), _iso(ahora()), tid))
        accion = "Cambió el estado de la tarea" if list(despues) == ["estado"] else "Editó la tarea"
        _aud(con, u, accion, "tarea", tid, t["responsable"], antes, despues, _txt(datos.get("motivo", ""), "el comentario", 300),
             grupo_id=t["grupo_id"], proyecto_id=t["proyecto_id"], tarea_id=tid)
        # si todas las tareas quedaron cerradas, se avisa (no se cierra el proyecto solo: lo decide una persona)
        abiertas = con.execute("SELECT COUNT(*) FROM cr_tareas WHERE proyecto_id=? AND estado NOT IN ('completada','cancelada')",
                               (t["proyecto_id"],)).fetchone()[0]
        con.commit()
        return {"ok": True, "proyecto_sin_tareas_abiertas": abiertas == 0}
    finally:
        con.close()


def derivar(u, tid, para, nota=""):
    _req(u)
    nota = _txt(nota, "la nota", 300)
    para = str(para or "").strip().lower()
    con = connect()
    try:
        t = _tarea(con, tid)
        _ver_grupo(con, u, t["grupo_id"])
        if not _puede_derivar(con, u, t):
            raise PermissionDenied("Solo el responsable de la tarea, un líder del grupo, Gerencia o Sistemas pueden derivarla.")
        if t["estado"] in TAREA_CERRADA:
            raise ValueError("La tarea está cerrada.")
        if not _miembro(con, t["grupo_id"], para):
            raise ValueError("Solo se puede derivar a un miembro del mismo grupo.")
        if para == t["responsable"]:
            raise ValueError("Esa persona ya es la responsable.")
        if t["responsable"]:            # quien la tenía deja de cronometrarla
            _cerrar_en_tarea(con, tid, u, "Se derivó la tarea", solo_email=t["responsable"])
        en = _iso(ahora())
        con.execute("UPDATE cr_tareas SET responsable=?, actualizado_en=? WHERE id=?", (para, en, tid))
        con.execute("INSERT INTO cr_derivaciones(tarea_id,de,para,por,en,nota) VALUES(?,?,?,?,?,?)", (tid, t["responsable"], para, u["email"], en, nota))
        accion = "Tomó la tarea" if para == u["email"] and not t["responsable"] else "Derivó la tarea"
        _aud(con, u, accion, "tarea", tid, para, {"responsable": t["responsable"]}, {"responsable": para}, nota,
             grupo_id=t["grupo_id"], proyecto_id=t["proyecto_id"], tarea_id=tid)
        con.commit()
        return {"ok": True}
    finally:
        con.close()


# ================================================================== cronómetro
def iniciar(u, tid):
    _req(u)
    con = connect()
    try:
        t = _tarea(con, tid)
        _ver_grupo(con, u, t["grupo_id"])
        g = _grupo(con, t["grupo_id"])
        if g["archivado"]:
            raise ValueError("El grupo está archivado.")
        if not _miembro(con, t["grupo_id"], u["email"]):
            raise ValueError("Para registrar tiempo en esta tarea tenés que ser miembro del grupo.")
        if t["proyecto_estado"] in PROYECTO_CERRADO:
            raise ValueError(f"El proyecto está {ESTADOS_PROYECTO[t['proyecto_estado']].lower()}.")
        if t["estado"] in TAREA_CERRADA:
            raise ValueError(f"La tarea está {ESTADOS_TAREA[t['estado']].lower()}: para seguir trabajándola, cambiale el estado.")
        actual = _corriendo(con, u["email"])
        pausada = None
        if actual:
            if actual["tarea_id"] == tid:
                return {"ok": True, "ya_corria": True}
            _cerrar(con, actual, u)
            pausada = {"tarea_id": actual["tarea_id"], "tarea": actual["titulo"]}
        en = ahora()
        con.execute("INSERT INTO cr_registros(tarea_id,email,inicio,origen,creado_en) VALUES(?,?,?,?,?)",
                    (tid, u["email"], _iso(en), "cronometro", _iso(en)))
        cambios = []
        if t["estado"] in ("pendiente", "en_espera", "en_revision"):
            con.execute("UPDATE cr_tareas SET estado='en_proceso', actualizado_en=? WHERE id=?", (_iso(en), tid))
            _aud(con, u, "Cambió el estado de la tarea", "tarea", tid, t["responsable"], {"estado": t["estado"]}, {"estado": "en_proceso"},
                 "Automático al iniciar el cronómetro", grupo_id=t["grupo_id"], proyecto_id=t["proyecto_id"], tarea_id=tid)
            cambios.append("tarea")
        if not t["responsable"]:
            con.execute("UPDATE cr_tareas SET responsable=? WHERE id=?", (u["email"], tid))
            con.execute("INSERT INTO cr_derivaciones(tarea_id,de,para,por,en,nota) VALUES(?,?,?,?,?,?)",
                        (tid, None, u["email"], u["email"], _iso(en), "La tomó al iniciar el cronómetro"))
        if t["proyecto_estado"] in ("planificado", "en_espera"):
            con.execute("UPDATE cr_proyectos SET estado='en_proceso', actualizado_en=? WHERE id=?", (_iso(en), t["proyecto_id"]))
            _aud(con, u, "Cambió el estado del proyecto", "proyecto", t["proyecto_id"], None, {"estado": t["proyecto_estado"]},
                 {"estado": "en_proceso"}, "Automático al iniciar el cronómetro", grupo_id=t["grupo_id"], proyecto_id=t["proyecto_id"])
            cambios.append("proyecto")
        con.commit()
        return {"ok": True, "pausada": pausada, "estado_cambiado": cambios}
    finally:
        con.close()


def pausar(u):
    _req(u)
    con = connect()
    try:
        r = _corriendo(con, u["email"])
        if not r:
            raise ValueError("No tenés ningún cronómetro corriendo.")
        seg = _cerrar(con, r, u)
        con.commit()
        return {"ok": True, "tarea_id": r["tarea_id"], "segundos": seg}
    finally:
        con.close()


def detener_de(u, email, motivo=""):
    """Gerencia o Sistemas pausan el cronómetro de otra persona (por ejemplo, se lo olvidó corriendo al irse)."""
    require(u, "crono_admin")
    motivo = _motivo(motivo)
    con = connect()
    try:
        r = _corriendo(con, str(email or "").strip().lower())
        if not r:
            raise ValueError("Esa persona no tiene un cronómetro corriendo.")
        _cerrar(con, r, u, motivo)
        con.commit()
        return {"ok": True}
    finally:
        con.close()


# ================================================================== corrección de tiempos
def _validar_rango(inicio, fin):
    a = _parse_dt(inicio, "hora de inicio")
    b = _parse_dt(fin, "hora de fin") if fin not in (None, "") else None
    if a.year < 2020:
        raise ValueError("La hora de inicio no es válida.")
    limite = ahora() + dt.timedelta(minutes=1)
    if a > limite or (b and b > limite):
        raise ValueError("No se pueden cargar tiempos en el futuro.")
    if b is not None:
        if b <= a:
            raise ValueError("La hora de fin tiene que ser posterior a la de inicio.")
        if (b - a).total_seconds() > MAX_REGISTRO_H * 3600:
            raise ValueError(f"Un registro no puede durar más de {MAX_REGISTRO_H} horas: cargalo en dos partes.")
    return a, b


def _solapa(con, email, a, b, excluir=None):
    fin = _iso(b or ahora())
    r = con.execute("SELECT r.id, r.inicio, r.fin, t.titulo FROM cr_registros r JOIN cr_tareas t ON t.id=r.tarea_id "
                    "WHERE r.email=? AND r.eliminado=0 AND r.id<>? AND r.inicio<? AND COALESCE(r.fin, ?)>?",
                    (email, excluir or 0, fin, _iso(ahora()), _iso(a))).fetchone()
    if r:
        raise ValueError(f"Se superpone con otro registro de la misma persona (tarea «{r['titulo']}», desde {r['inicio'][11:16]} del "
                         f"{r['inicio'][8:10]}/{r['inicio'][5:7]}). Corregí primero ese.")


def _reg_dict(r):
    return {"inicio": r["inicio"], "fin": r["fin"], "nota": r["nota"], "tarea_id": r["tarea_id"]}


def cargar_registro(u, tid, inicio, fin, nota="", motivo="", email=None):
    """Carga manual de un tiempo que no se cronometró (por ejemplo, se olvidó de iniciar el cronómetro)."""
    _req(u)
    motivo = _motivo(motivo)
    nota = _txt(nota, "la nota", 300)
    dueno = str(email or u["email"]).strip().lower()
    a, b = _validar_rango(inicio, fin)
    if b is None:
        raise ValueError("Falta la hora de fin.")
    con = connect()
    try:
        t = _tarea(con, tid)
        _ver_grupo(con, u, t["grupo_id"])
        _puede_corregir(con, u, dueno)
        _usuario_crono(con, dueno)
        if not _miembro(con, t["grupo_id"], dueno):
            raise ValueError("Esa persona no es miembro del grupo de la tarea.")
        _solapa(con, dueno, a, b)
        cur = con.execute("INSERT INTO cr_registros(tarea_id,email,inicio,fin,nota,origen,editado,creado_en) VALUES(?,?,?,?,?,?,?,?)",
                          (tid, dueno, _iso(a), _iso(b), nota, "manual", 0, _iso(ahora())))
        rid = cur.lastrowid
        _aud(con, u, "Cargó un tiempo a mano", "registro", rid, dueno, None, {"inicio": _iso(a), "fin": _iso(b), "nota": nota},
             motivo, grupo_id=t["grupo_id"], proyecto_id=t["proyecto_id"], tarea_id=tid)
        con.commit()
        return {"ok": True, "id": rid, "segundos": int((b - a).total_seconds())}
    finally:
        con.close()


def corregir_registro(u, rid, datos):
    _req(u)
    motivo = _motivo(datos.get("motivo"))
    con = connect()
    try:
        r = con.execute("SELECT * FROM cr_registros WHERE id=?", (rid,)).fetchone()
        if not r:
            raise LookupError("No existe ese registro.")
        if r["eliminado"]:
            raise ValueError("Ese registro está eliminado. Restauralo primero.")
        t = _tarea(con, r["tarea_id"])
        _ver_grupo(con, u, t["grupo_id"])
        _puede_corregir(con, u, r["email"])
        inicio = datos.get("inicio", r["inicio"])
        fin = datos.get("fin", r["fin"])
        a, b = _validar_rango(inicio, fin)
        nota = _txt(datos.get("nota", r["nota"]), "la nota", 300)
        destino = int(datos.get("tarea_id") or r["tarea_id"])
        if destino != r["tarea_id"]:                   # pasar el tiempo a otra tarea (se cargó en la equivocada)
            t2 = _tarea(con, destino)
            _ver_grupo(con, u, t2["grupo_id"])
            if not _miembro(con, t2["grupo_id"], r["email"]):
                raise ValueError("La persona no es miembro del grupo de esa tarea.")
        if b is None and r["fin"] is not None:
            raise ValueError("Falta la hora de fin.")
        _solapa(con, r["email"], a, b, excluir=rid)
        antes = _reg_dict(r)
        despues = {"inicio": _iso(a), "fin": _iso(b), "nota": nota, "tarea_id": destino}
        if antes == despues:
            return {"ok": True, "sin_cambios": True}
        con.execute("UPDATE cr_registros SET inicio=?, fin=?, nota=?, tarea_id=?, editado=1 WHERE id=?", (_iso(a), _iso(b), nota, destino, rid))
        _aud(con, u, "Corrigió un tiempo", "registro", rid, r["email"], antes, despues, motivo,
             grupo_id=t["grupo_id"], proyecto_id=t["proyecto_id"], tarea_id=r["tarea_id"])
        con.commit()
        return {"ok": True, "segundos": _seg(_iso(a), _iso(b))}
    finally:
        con.close()


def eliminar_registro(u, rid, motivo=""):
    _req(u)
    motivo = _motivo(motivo)
    con = connect()
    try:
        r = con.execute("SELECT * FROM cr_registros WHERE id=?", (rid,)).fetchone()
        if not r:
            raise LookupError("No existe ese registro.")
        if r["eliminado"]:
            raise ValueError("Ese registro ya estaba eliminado.")
        t = _tarea(con, r["tarea_id"])
        _ver_grupo(con, u, t["grupo_id"])
        _puede_corregir(con, u, r["email"])
        fin = r["fin"] or _iso(ahora())
        con.execute("UPDATE cr_registros SET eliminado=1, fin=?, editado=1 WHERE id=?", (fin, rid))
        _aud(con, u, "Eliminó un tiempo", "registro", rid, r["email"], _reg_dict(r) | {"fin": fin}, None, motivo,
             grupo_id=t["grupo_id"], proyecto_id=t["proyecto_id"], tarea_id=r["tarea_id"])
        con.commit()
        return {"ok": True}
    finally:
        con.close()


def restaurar_registro(u, rid, motivo=""):
    require(u, "crono_admin")
    motivo = _motivo(motivo)
    con = connect()
    try:
        r = con.execute("SELECT * FROM cr_registros WHERE id=?", (rid,)).fetchone()
        if not r:
            raise LookupError("No existe ese registro.")
        if not r["eliminado"]:
            raise ValueError("Ese registro no está eliminado.")
        t = _tarea(con, r["tarea_id"])
        _solapa(con, r["email"], dt.datetime.fromisoformat(r["inicio"]), dt.datetime.fromisoformat(r["fin"]), excluir=rid)
        con.execute("UPDATE cr_registros SET eliminado=0 WHERE id=?", (rid,))
        _aud(con, u, "Restauró un tiempo eliminado", "registro", rid, r["email"], None, _reg_dict(r), motivo,
             grupo_id=t["grupo_id"], proyecto_id=t["proyecto_id"], tarea_id=r["tarea_id"])
        con.commit()
        return {"ok": True}
    finally:
        con.close()


# ================================================================== equipo: valores hora y permisos
class _ValorHora:
    """Valor hora vigente de cada persona en una fecha (se guarda la historia: un aumento no cambia lo ya trabajado)."""

    def __init__(self, con):
        self.h = {}
        for r in con.execute("SELECT email, valor, desde FROM cr_valores ORDER BY email, desde, id"):
            self.h.setdefault(r["email"], []).append((r["desde"], r["valor"]))

    def en(self, email, fecha):
        v = 0.0
        for desde, valor in self.h.get(email, []):
            if desde <= fecha:
                v = valor
            else:
                break
        return v

    def actual(self, email):
        return self.en(email, dt.date.today().isoformat()) if email in self.h else None


def equipo(u):
    require(u, "crono_admin")
    con = connect()
    try:
        nombres = _nombres(con)
        valores = _ValorHora(con)
        grupos = {}
        for m in con.execute("SELECT m.email, g.nombre, m.lider FROM cr_miembros m JOIN cr_grupos g ON g.id=m.grupo_id WHERE g.archivado=0"):
            grupos.setdefault(m["email"], []).append(m["nombre"] + (" (líder)" if m["lider"] else ""))
        out = []
        for r in con.execute("SELECT * FROM users WHERE active=1 ORDER BY name"):
            if r["role"] == SERVICE_ROLE or not can(r["role"], "crono"):
                continue
            c = _corriendo(con, r["email"])
            d = {"email": r["email"], "nombre": r["name"], "area": r["role"], "grupos": grupos.get(r["email"], []),
                 "permiso": _permiso_vigente(con, r["email"]), "corriendo": _corriendo_dict(con, c, nombres)}
            if ve_valores(u):
                d["valor_hora"] = valores.actual(r["email"])
                prox = [x for x in valores.h.get(r["email"], []) if x[0] > dt.date.today().isoformat()]
                d["proximo_valor"] = {"desde": prox[0][0], "valor": prox[0][1]} if prox else None
            out.append(d)
        return {"personas": out, "valores": ve_valores(u), "moneda": moneda()}
    finally:
        con.close()


def cargar_valor(u, email, valor, desde=None):
    require(u, "crono_valores")
    valor = _num(valor, "el valor hora", vacio_ok=False)
    desde = _parse_date(desde, "fecha desde") or dt.date.today()
    con = connect()
    try:
        r = _usuario_crono(con, email)
        vh = _ValorHora(con)
        previo = vh.en(r["email"], desde.isoformat()) if r["email"] in vh.h else None
        con.execute("INSERT INTO cr_valores(email,valor,desde,cargado_por,cargado_en) VALUES(?,?,?,?,?)",
                    (r["email"], valor, desde.isoformat(), u["email"], _iso(ahora())))
        _aud(con, u, "Cargó el valor hora", "valor_hora", None, r["email"], {"valor": previo}, {"valor": valor, "desde": desde.isoformat()})
        con.commit()
        return {"ok": True}
    finally:
        con.close()


def historial_valores(u, email):
    require(u, "crono_valores")
    con = connect()
    try:
        nombres = _nombres(con)
        return [dict(r) | {"cargado_por_nombre": nombres.get(r["cargado_por"], r["cargado_por"])}
                for r in con.execute("SELECT * FROM cr_valores WHERE email=? ORDER BY desde DESC, id DESC", (str(email).lower(),))]
    finally:
        con.close()


def dar_permiso(u, email, activo=True, hasta=None):
    """Permiso para que una persona corrija SUS PROPIOS tiempos (cargar a mano, corregir, eliminar). Puede tener vencimiento."""
    require(u, "crono_admin")
    hasta = _parse_date(hasta, "fecha de vencimiento")
    if hasta and hasta < dt.date.today():
        raise ValueError("La fecha de vencimiento ya pasó.")
    con = connect()
    try:
        r = _usuario_crono(con, email)
        previo = con.execute("SELECT * FROM cr_permisos WHERE email=?", (r["email"],)).fetchone()
        if activo:
            con.execute("INSERT INTO cr_permisos(email,hasta,otorgado_por,otorgado_en) VALUES(?,?,?,?) ON CONFLICT(email) DO UPDATE SET "
                        "hasta=excluded.hasta, otorgado_por=excluded.otorgado_por, otorgado_en=excluded.otorgado_en",
                        (r["email"], hasta.isoformat() if hasta else None, u["email"], _iso(ahora())))
            _aud(con, u, "Dio permiso para corregir sus tiempos", "permiso", None, r["email"],
                 {"hasta": previo["hasta"]} if previo else None, {"hasta": hasta.isoformat() if hasta else "sin vencimiento"})
        else:
            if not previo:
                raise ValueError("Esa persona no tenía permiso.")
            con.execute("DELETE FROM cr_permisos WHERE email=?", (r["email"],))
            _aud(con, u, "Quitó el permiso para corregir tiempos", "permiso", None, r["email"], {"hasta": previo["hasta"]}, None)
        con.commit()
        return {"ok": True}
    finally:
        con.close()


# ================================================================== informes
def _filtros(f):
    f = f or {}
    hoy = dt.date.today()
    desde = _parse_date(f.get("desde"), "fecha desde") or hoy.replace(day=1)
    hasta = _parse_date(f.get("hasta"), "fecha hasta") or hoy
    if hasta < desde:
        raise ValueError("La fecha «hasta» es anterior a «desde».")
    if (hasta - desde).days > 3700:
        raise ValueError("El período es demasiado largo (máximo 10 años).")

    def ent(k):
        v = f.get(k)
        if v in (None, "", "0"):
            return None
        try:
            return int(v)
        except (TypeError, ValueError):
            raise ValueError(f"Filtro inválido: {k}.")
    out = {"desde": desde, "hasta": hasta, "grupo": ent("grupo"), "proyecto": ent("proyecto"), "tarea": ent("tarea"),
           "persona": (str(f.get("persona") or "").strip().lower() or None), "estado_tarea": f.get("estado_tarea") or None,
           "estado_proyecto": f.get("estado_proyecto") or None, "origen": f.get("origen") or None,
           "agrupar": f.get("agrupar") or "persona"}
    if out["estado_tarea"] and out["estado_tarea"] not in ESTADOS_TAREA:
        raise ValueError("Estado de tarea inválido.")
    if out["estado_proyecto"] and out["estado_proyecto"] not in ESTADOS_PROYECTO:
        raise ValueError("Estado de proyecto inválido.")
    if out["origen"] and out["origen"] not in ("cronometro", "manual", "editado"):
        raise ValueError("Origen inválido.")
    if out["agrupar"] not in AGRUPACIONES:
        raise ValueError("Agrupación inválida.")
    return out


def _alcance(con, u):
    """Qué registros puede ver en los informes: Gerencia/Sistemas todo; un líder, todo su grupo; el resto, solo lo suyo."""
    if es_admin(u):
        return None, None
    lider_de = [r["grupo_id"] for r in con.execute("SELECT grupo_id FROM cr_miembros WHERE email=? AND lider=1", (u["email"],))]
    return lider_de, u["email"]


def _registros(con, u, f):
    lider_de, propio = _alcance(con, u)
    q = ["SELECT r.*, t.titulo AS tarea, t.estado AS tarea_estado, t.prioridad, t.responsable, t.proyecto_id, "
         "p.nombre AS proyecto, p.estado AS proyecto_estado, p.cliente, p.tarifa, p.grupo_id, g.nombre AS grupo "
         "FROM cr_registros r JOIN cr_tareas t ON t.id=r.tarea_id JOIN cr_proyectos p ON p.id=t.proyecto_id "
         "JOIN cr_grupos g ON g.id=p.grupo_id WHERE r.eliminado=0 AND substr(r.inicio,1,10) BETWEEN ? AND ?"]
    args = [f["desde"].isoformat(), f["hasta"].isoformat()]
    if propio is not None:
        if lider_de:
            q.append(f"AND (r.email=? OR p.grupo_id IN ({','.join('?' * len(lider_de))}))")
            args += [propio, *lider_de]
        else:
            q.append("AND r.email=?")
            args.append(propio)
    for campo, col in (("grupo", "p.grupo_id"), ("proyecto", "t.proyecto_id"), ("tarea", "r.tarea_id"), ("persona", "r.email"),
                       ("estado_tarea", "t.estado"), ("estado_proyecto", "p.estado")):
        if f[campo] is not None:
            q.append(f"AND {col}=?")
            args.append(f[campo])
    if f["origen"] == "editado":
        q.append("AND r.editado=1")
    elif f["origen"]:
        q.append("AND r.origen=?")
        args.append(f["origen"])
    q.append("ORDER BY r.inicio")
    return con.execute(" ".join(q), args).fetchall()


def _clave(r, agrupar, nombres):
    d = dt.date.fromisoformat(r["inicio"][:10])
    if agrupar == "persona":
        return r["email"], nombres.get(r["email"], r["email"])
    if agrupar == "proyecto":
        return r["proyecto_id"], f"{r['proyecto']} · {r['grupo']}"
    if agrupar == "tarea":
        return r["tarea_id"], f"{r['tarea']} · {r['proyecto']}"
    if agrupar == "grupo":
        return r["grupo_id"], r["grupo"]
    if agrupar == "dia":
        return d.isoformat(), d.strftime("%d/%m/%Y")
    if agrupar == "semana":
        lunes = d - dt.timedelta(days=d.weekday())
        return lunes.isoformat(), f"Semana del {lunes.strftime('%d/%m/%Y')}"
    if agrupar == "mes":
        return d.strftime("%Y-%m"), d.strftime("%m/%Y")
    return r["tarea_estado"], ESTADOS_TAREA.get(r["tarea_estado"], r["tarea_estado"])


def _calcular(con, u, f):
    nombres = _nombres(con)
    valores = _ValorHora(con) if ve_valores(u) else None
    filas = []
    for r in _registros(con, u, f):
        s = _seg(r["inicio"], r["fin"])
        x = {"id": r["id"], "fecha": r["inicio"][:10], "inicio": r["inicio"], "fin": r["fin"], "segundos": s, "email": r["email"],
             "nombre": nombres.get(r["email"], r["email"]), "grupo_id": r["grupo_id"], "grupo": r["grupo"],
             "proyecto_id": r["proyecto_id"], "proyecto": r["proyecto"], "proyecto_estado": r["proyecto_estado"], "cliente": r["cliente"],
             "tarea_id": r["tarea_id"], "tarea": r["tarea"], "tarea_estado": r["tarea_estado"], "origen": r["origen"],
             "editado": bool(r["editado"]), "nota": r["nota"], "en_curso": r["fin"] is None, "_row": r}
        if valores:
            vh = valores.en(r["email"], x["fecha"])
            tf = r["tarifa"] if r["tarifa"] is not None else vh
            x.update({"valor_hora": vh, "importe": round(s / 3600 * vh, 2), "tarifa": tf, "facturacion": round(s / 3600 * tf, 2)})
        filas.append(x)
    return filas, nombres, valores


def informe(u, f):
    _req(u)
    f = _filtros(f)
    con = connect()
    try:
        filas, nombres, valores = _calcular(con, u, f)
        grupos = {}
        for x in filas:
            k, label = _clave(x["_row"], f["agrupar"], nombres)
            g = grupos.setdefault(k, {"clave": k, "label": label, "segundos": 0, "registros": 0, "personas": set(), "tareas": set(),
                                      "importe": 0.0, "facturacion": 0.0})
            g["segundos"] += x["segundos"]
            g["registros"] += 1
            g["personas"].add(x["email"])
            g["tareas"].add(x["tarea_id"])
            if valores:
                g["importe"] += x["importe"]
                g["facturacion"] += x["facturacion"]
        orden = sorted(grupos.values(), key=(lambda g: g["clave"]) if f["agrupar"] in ("dia", "semana", "mes") else (lambda g: -g["segundos"]))
        tabla = []
        for g in orden:
            d = {"clave": g["clave"], "label": g["label"], "segundos": g["segundos"], "registros": g["registros"],
                 "personas": len(g["personas"]), "tareas": len(g["tareas"])}
            if valores:
                d["importe"], d["facturacion"] = round(g["importe"], 2), round(g["facturacion"], 2)
            tabla.append(d)
        tot = {"segundos": sum(x["segundos"] for x in filas), "registros": len(filas), "personas": len({x["email"] for x in filas}),
               "proyectos": len({x["proyecto_id"] for x in filas}), "tareas": len({x["tarea_id"] for x in filas}),
               "en_curso": sum(1 for x in filas if x["en_curso"])}
        if valores:
            tot["importe"] = round(sum(x["importe"] for x in filas), 2)
            tot["facturacion"] = round(sum(x["facturacion"] for x in filas), 2)
        registros = [{k: v for k, v in x.items() if k != "_row"} for x in filas[-500:]][::-1]
        return {"filtros": {k: (v.isoformat() if isinstance(v, dt.date) else v) for k, v in f.items()}, "totales": tot,
                "tabla": tabla, "registros": registros, "registros_total": len(filas), "valores": bool(valores),
                "moneda": moneda(), "alcance": "todo" if es_admin(u) else ("grupo" if _alcance(con, u)[0] else "propio")}
    finally:
        con.close()


def opciones(u):
    """Lo que se puede elegir en los filtros de informes (según lo que la persona puede ver)."""
    _req(u)
    con = connect()
    try:
        nombres = _nombres(con)
        gids = _grupos_de(con, u)
        lider_de, propio = _alcance(con, u)
        grupos = [{"id": g["id"], "nombre": g["nombre"]} for g in con.execute("SELECT id, nombre FROM cr_grupos ORDER BY nombre") if g["id"] in gids]
        proyectos = [{"id": p["id"], "nombre": p["nombre"], "grupo_id": p["grupo_id"]}
                     for p in con.execute("SELECT id, nombre, grupo_id FROM cr_proyectos ORDER BY nombre") if p["grupo_id"] in gids]
        if propio is None:
            personas = [r["email"] for r in con.execute("SELECT email, role FROM users WHERE active=1 ORDER BY name")
                        if r["role"] != SERVICE_ROLE and can(r["role"], "crono")]
            personas += [r["email"] for r in con.execute("SELECT DISTINCT email FROM cr_registros") if r["email"] not in personas]
        else:
            personas = {propio}
            for gid in lider_de or []:
                personas |= {m["email"] for m in con.execute("SELECT email FROM cr_miembros WHERE grupo_id=?", (gid,))}
            personas = sorted(personas)
        return {"grupos": grupos, "proyectos": proyectos,
                "personas": [{"email": e, "nombre": nombres.get(e, e)} for e in personas],
                "estados_tarea": ESTADOS_TAREA, "estados_proyecto": ESTADOS_PROYECTO, "prioridades": PRIORIDADES,
                "agrupaciones": AGRUPACIONES, "origenes": {**ORIGENES, "editado": "Corregidos"}, "valores": ve_valores(u),
                "admin": es_admin(u), "moneda": moneda()}
    finally:
        con.close()


# ================================================================== auditoría
_ENTIDADES = {"registro": "Tiempo", "tarea": "Tarea", "proyecto": "Proyecto", "grupo": "Grupo", "miembro": "Miembro",
              "valor_hora": "Valor hora", "permiso": "Permiso"}


def _aud_dict(r, nombres):
    d = dict(r)
    d["antes"] = json.loads(r["antes"]) if r["antes"] else None
    d["despues"] = json.loads(r["despues"]) if r["despues"] else None
    d["por_nombre"] = nombres.get(r["por"], r["por"])
    d["persona_nombre"] = nombres.get(r["persona"], r["persona"] or "")
    d["entidad_label"] = _ENTIDADES.get(r["entidad"], r["entidad"])
    return d


def auditoria(u, f=None):
    _req(u)
    f = f or {}
    hoy = dt.date.today()
    desde = _parse_date(f.get("desde"), "fecha desde") or (hoy - dt.timedelta(days=30))
    hasta = _parse_date(f.get("hasta"), "fecha hasta") or hoy
    con = connect()
    try:
        nombres = _nombres(con)
        q = ["SELECT a.*, t.titulo AS tarea, p.nombre AS proyecto, g.nombre AS grupo FROM cr_auditoria a "
             "LEFT JOIN cr_tareas t ON t.id=a.tarea_id LEFT JOIN cr_proyectos p ON p.id=a.proyecto_id LEFT JOIN cr_grupos g ON g.id=a.grupo_id "
             "WHERE substr(a.en,1,10) BETWEEN ? AND ?"]
        args = [desde.isoformat(), hasta.isoformat()]
        if not es_admin(u):              # cada persona ve lo que la afecta a ella o lo que hizo ella
            q.append("AND (a.persona=? OR a.por=?)")
            args += [u["email"], u["email"]]
        if f.get("persona"):
            q.append("AND (a.persona=? OR a.por=?)")
            args += [str(f["persona"]).lower()] * 2
        cat = f.get("categoria") or "tiempos"
        if cat == "tiempos":
            q.append("AND a.entidad IN ('registro','valor_hora','permiso')")
        elif cat != "todo":
            if cat not in _ENTIDADES:
                raise ValueError("Categoría inválida.")
            q.append("AND a.entidad=?")
            args.append(cat)
        q.append("ORDER BY a.id DESC LIMIT 1000")
        out = []
        for r in con.execute(" ".join(q), args):
            d = _aud_dict(r, nombres)
            if r["entidad"] == "valor_hora" and not ve_valores(u):
                d["antes"] = d["despues"] = None               # el monto solo lo ven Gerencia y Sistemas
            out.append(d)
        return {"desde": desde.isoformat(), "hasta": hasta.isoformat(), "filas": out, "entidades": _ENTIDADES,
                "personas": _personas_crono(con) if es_admin(u) else {}}
    finally:
        con.close()


# ================================================================== exportar a Excel
def exportar(u, f):
    """Excel corto con lo mismo que se ve en pantalla con esos filtros: hoja «Informe» (la tabla agrupada como se eligió,
    con total) y hoja «Detalle» (cada tiempo cargado). Devuelve {name, base64} (la pantalla lo baja como archivo)."""
    _req(u)
    from openpyxl import Workbook
    from openpyxl.formatting.rule import DataBarRule
    from openpyxl.styles import Alignment, Border, PatternFill, Side
    from openpyxl.styles import Font as _Font

    def Font(**kw):
        return _Font(name="Calibri", **kw)
    from openpyxl.utils import get_column_letter

    f = _filtros(f)
    con = connect()
    try:
        filas, nombres, valores = _calcular(con, u, f)
        mon = moneda()
        FMT_H, FMT_HM, FMT_M = "0.00", "[h]:mm", f'"{mon}" #,##0.00'
        NAR, GRIS = PatternFill("solid", fgColor="C2540A"), PatternFill("solid", fgColor="EEF2F5")
        BLANCO, NEGRITA = Font(bold=True, color="FFFFFF"), Font(bold=True)
        LINEA = Border(top=Side(style="thin", color="94A3B8"))

        def H(sg):
            return round(sg / 3600, 4)

        def D(sg):
            return sg / 86400

        # ---- qué filtros se usaron (una sola línea arriba de cada hoja)
        partes = [f"Período: {f['desde'].strftime('%d/%m/%Y')} al {f['hasta'].strftime('%d/%m/%Y')}"]
        if f["grupo"]:
            g = con.execute("SELECT nombre FROM cr_grupos WHERE id=?", (f["grupo"],)).fetchone()
            partes.append(f"Grupo: {g['nombre'] if g else f['grupo']}")
        if f["proyecto"]:
            p = con.execute("SELECT nombre FROM cr_proyectos WHERE id=?", (f["proyecto"],)).fetchone()
            partes.append(f"Proyecto: {p['nombre'] if p else f['proyecto']}")
        if f["tarea"]:
            t = con.execute("SELECT titulo FROM cr_tareas WHERE id=?", (f["tarea"],)).fetchone()
            partes.append(f"Tarea: {t['titulo'] if t else f['tarea']}")
        if f["persona"]:
            partes.append(f"Trabajador: {nombres.get(f['persona'], f['persona'])}")
        if f["estado_tarea"]:
            partes.append(f"Estado de la tarea: {ESTADOS_TAREA[f['estado_tarea']]}")
        if f["estado_proyecto"]:
            partes.append(f"Estado del proyecto: {ESTADOS_PROYECTO[f['estado_proyecto']]}")
        if f["origen"]:
            partes.append(f"Origen: {({**ORIGENES, 'editado': 'Solo corregidos'})[f['origen']]}")
        filtros_txt = " · ".join(partes)
        generado = f"Generado el {ahora().strftime('%d/%m/%Y %H:%M')} por {nombres.get(u['email'], u['email'])}"

        wb = Workbook()
        wb.remove(wb.active)
        NAR_CLARO, CREMA, BORDE = "FDEBDD", "FFF8F3", "E5E7EB"
        fino = Side(style="thin", color=BORDE)

        def portada(ws, titulo, ncols):
            """Franja naranja con el título, los filtros usados y quién lo generó."""
            ws.sheet_view.showGridLines = False
            ultima = get_column_letter(ncols)
            for fila, texto, fuente, relleno, alto in [
                    (1, titulo, Font(bold=True, size=16, color="FFFFFF"), NAR, 34),
                    (2, filtros_txt, Font(size=11, color="3F4A54"), PatternFill("solid", fgColor=NAR_CLARO), 22),
                    (3, generado, Font(italic=True, size=9, color="7A8691"), None, 18)]:
                ws.merge_cells(f"A{fila}:{ultima}{fila}")
                c = ws.cell(fila, 1, texto)
                c.font, c.alignment = fuente, Alignment(vertical="center", indent=1)
                if relleno:
                    for j in range(1, ncols + 1):
                        ws.cell(fila, j).fill = relleno
                ws.row_dimensions[fila].height = alto
            ws.page_setup.orientation = "landscape"
            ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
            ws.sheet_properties.pageSetUpPr.fitToPage = True
            ws.print_options.horizontalCentered = True

        def tarjetas(ws, fila, datos):
            """Recuadros con los totales: etiqueta chica arriba, número grande abajo."""
            for j, (etiqueta, valor, fmt) in enumerate(datos, start=1):
                e, v = ws.cell(fila, j, etiqueta.upper()), ws.cell(fila + 1, j, valor)
                e.font, v.font = Font(size=8, bold=True, color="7A8691"), Font(size=14 if fmt == FMT_M else 16, bold=True, color="1F2A33")
                e.alignment = v.alignment = Alignment(horizontal="center", vertical="center")
                v.number_format = fmt
                for c in (e, v):
                    c.fill = PatternFill("solid", fgColor="F6F8FA")
                e.border = Border(left=fino, right=fino, top=fino)
                v.border = Border(left=fino, right=fino, bottom=fino)
            ws.row_dimensions[fila].height, ws.row_dimensions[fila + 1].height = 18, 30

        def tabla(ws, h0, cols, rows, totales, anchos, barra=None):
            """Encabezado naranja, filas alternadas, total resaltado y filtros en el encabezado."""
            for j, (nom, _, al) in enumerate(cols, start=1):
                c = ws.cell(h0, j, nom)
                c.font, c.fill = BLANCO, NAR
                c.alignment = Alignment(horizontal=al, vertical="center", wrap_text=True, indent=1 if al != "center" else 0)
            ws.row_dimensions[h0].height = 26
            for i, row in enumerate(rows, start=h0 + 1):
                relleno = PatternFill("solid", fgColor=CREMA) if (i - h0) % 2 == 0 else None
                for j, v in enumerate(row, start=1):
                    _, fmt, al = cols[j - 1]
                    c = ws.cell(i, j, v)
                    c.alignment = Alignment(horizontal=al, vertical="center", indent=1 if al != "center" else 0, wrap_text=(al == "left"))
                    c.border = Border(bottom=fino)
                    if fmt:
                        c.number_format = fmt
                    if relleno:
                        c.fill = relleno
                ws.row_dimensions[i].height = 20
            n = len(rows)
            if not n:
                ws.merge_cells(start_row=h0 + 1, start_column=1, end_row=h0 + 1, end_column=len(cols))
                c = ws.cell(h0 + 1, 1, "No hay tiempos cargados con estos filtros.")
                c.font, c.alignment = Font(italic=True, color="7A8691"), Alignment(horizontal="center", vertical="center")
                ws.row_dimensions[h0 + 1].height = 28
            else:
                tr = h0 + n + 1
                for j in range(1, len(cols) + 1):
                    c = ws.cell(tr, j)
                    c.fill, c.border = PatternFill("solid", fgColor=NAR_CLARO), Border(top=Side(style="medium", color="C2540A"))
                    c.alignment = Alignment(horizontal=cols[j - 1][2], vertical="center", indent=1 if cols[j - 1][2] != "center" else 0)
                ws.cell(tr, 1, "Total").font = Font(bold=True, color="7C2D12")
                for j in totales:
                    L = get_column_letter(j)
                    c = ws.cell(tr, j, f"=SUM({L}{h0 + 1}:{L}{h0 + n})")
                    c.font, c.number_format = Font(bold=True, color="7C2D12"), cols[j - 1][1] or "General"
                ws.row_dimensions[tr].height = 24
                ws.auto_filter.ref = f"A{h0}:{get_column_letter(len(cols))}{h0 + n}"
                if barra:
                    L = get_column_letter(barra)
                    ws.conditional_formatting.add(f"{L}{h0 + 1}:{L}{h0 + n}",
                                                  DataBarRule(start_type="num", start_value=0, end_type="max", color="F4A672"))
            ws.freeze_panes = f"A{h0 + 1}"
            for j, w in enumerate(anchos, start=1):
                ws.column_dimensions[get_column_letter(j)].width = w

        # ---- Informe: la misma tabla de la pantalla, agrupada como se eligió
        grupos = {}
        for x in filas:
            k, label = _clave(x["_row"], f["agrupar"], nombres)
            g = grupos.setdefault(k, {"clave": k, "label": label, "s": 0, "n": 0, "imp": 0.0, "fac": 0.0})
            g["s"] += x["segundos"]; g["n"] += 1
            if valores:
                g["imp"] += x["importe"]; g["fac"] += x["facturacion"]
        cronologico = f["agrupar"] in ("dia", "semana", "mes")
        orden = sorted(grupos.values(), key=(lambda g: g["clave"]) if cronologico else (lambda g: -g["s"]))
        tot_s = sum(x["segundos"] for x in filas)
        agr = AGRUPACIONES[f["agrupar"]]
        cols = [(agr, None, "left"), ("Horas", FMT_HM, "center"), ("% del total", "0%", "center"), ("Registros", "0", "center")]
        anchos = [max(26, min(46, max([len(str(g["label"])) for g in orden] + [10]) + 4)), 16, 16, 16]
        if valores:
            cols += [("Remuneración", FMT_M, "right"), ("Facturación", FMT_M, "right")]
            anchos += [22, 22]
        rows = []
        for g in orden:
            r = [g["label"], D(g["s"]), (g["s"] / tot_s) if tot_s else 0, g["n"]]
            if valores:
                r += [round(g["imp"], 2), round(g["fac"], 2)]
            rows.append(r)
        ws = wb.create_sheet("Informe")
        portada(ws, f"Cronos · Horas por {agr.lower()}", len(cols))
        datos = [("Horas trabajadas", D(tot_s), FMT_HM), ("Registros", len(filas), "0"),
                 ("Personas", len({x["email"] for x in filas}), "0"), ("Proyectos", len({x["proyecto_id"] for x in filas}), "0")]
        if valores:
            datos += [("Remuneración", round(sum(x["importe"] for x in filas), 2), FMT_M),
                      ("Facturación", round(sum(x["facturacion"] for x in filas), 2), FMT_M)]
        tarjetas(ws, 5, datos)
        tabla(ws, 8, cols, rows, [2, 3, 4] + ([5, 6] if valores else []), anchos, barra=2)
        if rows:
            ws.cell(8 + len(rows) + 1, 3).value = 1 if tot_s else 0        # el % total es 100 %, no una suma redondeada
        nota = 8 + max(len(rows), 1) + 3
        for txt in ["Horas en formato horas:minutos (44:25 = 44 horas y 25 minutos).",
                    "La hoja «Detalle» tiene cada tiempo cargado, uno por fila."]:
            c = ws.cell(nota, 1, "• " + txt)
            c.font = Font(size=9, color="7A8691")
            nota += 1

        # ---- Detalle: cada tiempo cargado, con lo justo para entenderlo
        cols = [("Fecha", "[$-es-AR]ddd dd/mm/yyyy", "center"), ("Trabajador", None, "left"), ("Proyecto", None, "left"), ("Tarea", None, "left"),
                ("Inicio", "hh:mm", "center"), ("Fin", "hh:mm", "center"), ("Horas", FMT_HM, "center")]
        anchos = [16, 22, 28, 32, 10, 10, 11]
        if valores:
            cols.append(("Remuneración", FMT_M, "right")); anchos.append(18)
        cols.append(("Nota", None, "left")); anchos.append(38)
        rows = []
        for x in filas:
            fin = dt.datetime.fromisoformat(x["fin"]) if x["fin"] else None
            nota = x["nota"] or ""
            if x["en_curso"]:
                nota = ("Cronómetro en curso. " + nota).strip()
            if x["editado"]:
                nota = (nota + " (corregido)").strip()
            r = [dt.date.fromisoformat(x["fecha"]), x["nombre"], x["proyecto"], x["tarea"], dt.datetime.fromisoformat(x["inicio"]),
                 fin, D(x["segundos"])]
            if valores:
                r.append(x["importe"])
            r.append(nota or None)
            rows.append(r)
        ws = wb.create_sheet("Detalle")
        portada(ws, "Cronos · Detalle de tiempos", len(cols))
        tabla(ws, 5, cols, rows, [7] + ([8] if valores else []), anchos)

        buf = io.BytesIO()
        wb.save(buf)
        nombre = f"cronos_{f['desde'].isoformat()}_a_{f['hasta'].isoformat()}.xlsx"
        return {"name": nombre, "base64": base64.b64encode(buf.getvalue()).decode("ascii")}
    finally:
        con.close()


def _txt_cambio(d):
    if not d:
        return ""
    etiquetas = {"inicio": "inicio", "fin": "fin", "nota": "nota", "tarea_id": "tarea", "estado": "estado", "responsable": "responsable",
                 "valor": "valor", "desde": "desde", "hasta": "hasta", "lider": "líder", "titulo": "título", "nombre": "nombre"}
    partes = []
    for k, v in d.items():
        if isinstance(v, str) and len(v) == 19 and v[10] == "T":
            v = f"{v[8:10]}/{v[5:7]} {v[11:16]}"
        v = ESTADOS_TAREA.get(v, ESTADOS_PROYECTO.get(v, v)) if k == "estado" else v
        partes.append(f"{etiquetas.get(k, k)}: {'—' if v in (None, '') else v}")
    return "; ".join(partes)
