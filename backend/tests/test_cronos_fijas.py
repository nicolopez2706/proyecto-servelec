"""Pruebas de las tareas que se repiten: tareas del mes (Administración) y tareas fijas de proyecto (Ingeniería),
y del área Administración (solo Cronos)."""
import datetime as dt

import pytest

from test_core import env  # noqa: F401
from app import cronos, cronos_fijas as F
from app.permissions import PermissionDenied


def _reloj(monkeypatch, cuando):
    monkeypatch.setattr(cronos, "ahora", lambda: cuando)


@pytest.fixture()
def adm(env, monkeypatch):
    services, u, docs, data = env
    from app import db
    from app.security import hash_password
    con = db.connect()
    for e, n, r in [("adm@x", "Ana", "Administración"), ("adm2@x", "Beto", "Administración")]:
        con.execute("INSERT INTO users(email,name,role,pw_hash) VALUES(?,?,?,?)", (e, n, r, hash_password("clave1234")))
    con.commit(); con.close()
    for k in ("adm@x", "adm2@x"):
        u[k] = services.get_user(k)
    _reloj(monkeypatch, dt.datetime(2026, 12, 4, 9, 0))
    g = cronos.crear_grupo(u["ger@x"], "Administración", "Tareas administrativas")
    cronos.agregar_miembro(u["ger@x"], g["id"], "adm@x")
    cronos.agregar_miembro(u["ger@x"], g["id"], "adm2@x")
    return u, g["id"]


def test_administracion_solo_cronos(adm):
    u, gid = adm
    from app.router import dispatch
    from app.security import make_token
    tok = make_token("adm@x")
    st, me = dispatch("GET", "/api/me", token=tok)
    assert st == 200 and "crono" in me["perms"] and "view" not in me["perms"] and "Administración" in me["roles"]
    assert dispatch("GET", "/api/orders", token=tok)[0] == 403              # no ve la documentación ni los pedidos
    assert dispatch("GET", "/api/crono/resumen", token=tok)[0] == 200


def test_tareas_del_mes(adm, monkeypatch):
    u, gid = adm
    # una tarea que se repite todos los meses, con responsable y día de entrega: aparece ya en diciembre
    r = F.crear_tarea_mes(u["adm@x"], gid, "2026-12", {"titulo": "Liquidar IVA", "responsable": "adm2@x", "dia": 20, "repetir": "si"})
    assert r["tarea_id"]
    # una tarea solo para este mes
    F.crear_tarea_mes(u["adm2@x"], gid, "2026-12", {"titulo": "Inventario de fin de año", "repetir": "no"})
    # una que arranca recién el mes que viene
    F.crear_tarea_mes(u["adm@x"], gid, "2026-12", {"titulo": "Conciliación bancaria", "dia": 31, "repetir": "proximo"})
    m = F.ver_mes(u["adm@x"], gid, "2026-12")
    assert m["nombre_mes"] == "Diciembre 2026"
    assert sorted(t["titulo"] for t in m["tareas"]) == ["Inventario de fin de año", "Liquidar IVA"]
    iva = next(t for t in m["tareas"] if t["titulo"] == "Liquidar IVA")
    assert iva["responsable"] == "adm2@x" and iva["vence"] == "2026-12-20" and iva["fija"]
    assert m["avance"]["total"] == 2 and m["avance"]["completadas"] == 0 and not m["avance"]["completo"]
    assert len(m["fijas"]) == 2
    # el proyecto del mes no aparece entre los proyectos del grupo
    assert cronos.obtener_grupo(u["adm@x"], gid)["proyectos"] == []
    # se cronometra y se completa como cualquier tarea
    cronos.iniciar(u["adm2@x"], iva["id"])
    cronos.pausar(u["adm2@x"])
    cronos.editar_tarea(u["adm2@x"], iva["id"], {"estado": "completada"})
    a = F.ver_mes(u["adm@x"], gid, "2026-12")["avance"]
    assert a["completadas"] == 1 and a["abiertas"] == 1
    # en el tablero se ve el avance del mes
    res = cronos.resumen(u["adm@x"])
    assert res["meses"][0]["completadas"] == 1 and res["meses"][0]["total"] == 2

    # llega enero: el portal arma el mes solo, con las que se repiten; el inventario no vuelve
    _reloj(monkeypatch, dt.datetime(2027, 1, 2, 8, 0))
    assert F.generar_meses() == 1
    ene = F.ver_mes(u["adm@x"], gid)
    assert ene["mes"] == "2027-01"
    assert sorted((t["titulo"], t["vence"]) for t in ene["tareas"]) == [("Conciliación bancaria", "2027-01-31"), ("Liquidar IVA", "2027-01-20")]
    assert F.generar_meses() == 1 and len(F.ver_mes(u["adm@x"], gid)["tareas"]) == 2     # no se duplican
    # diciembre quedó con una abierta: figura como mes incompleto
    res = F.meses_resumen(u["adm@x"])
    assert res["grupos"][0]["meses_incompletos"] == [{"mes": "2026-12", "nombre_mes": "Diciembre 2026", "abiertas": 1}]
    # en un mes pasado no se cargan tareas nuevas que se repitan
    with pytest.raises(ValueError):
        F.crear_tarea_mes(u["adm@x"], gid, "2026-11", {"titulo": "Algo", "repetir": "si"})
    with pytest.raises(ValueError):
        F.crear_tarea_mes(u["adm@x"], gid, "2026-10", {"titulo": "Algo", "repetir": "no"})    # ese mes no existe
    # pero sí una tarea suelta en diciembre (el mes existe)
    F.crear_tarea_mes(u["adm@x"], gid, "2026-12", {"titulo": "Se olvidó", "repetir": "no"})


def test_editar_y_dejar_de_repetir(adm, monkeypatch):
    u, gid = adm
    r = F.crear_tarea_mes(u["adm@x"], gid, "2026-12", {"titulo": "Sueldos", "dia": 5, "repetir": "si"})
    # cambiar la tarea fija: también cambia la copia de este mes porque nadie la empezó
    x = F.editar_fija(u["adm@x"], r["id"], {"titulo": "Liquidar sueldos", "responsable": "adm@x", "dia": 3})
    assert x["tarea_del_mes_actualizada"]
    t = cronos.obtener_tarea(u["adm@x"], r["tarea_id"])
    assert t["titulo"] == "Liquidar sueldos" and t["responsable"] == "adm@x" and t["vence"] == "2026-12-03"
    # si ya se empezó, la copia del mes no se toca
    cronos.iniciar(u["adm@x"], r["tarea_id"])
    assert not F.editar_fija(u["adm@x"], r["id"], {"titulo": "Sueldos y cargas"})["tarea_del_mes_actualizada"]
    assert cronos.obtener_tarea(u["adm@x"], r["tarea_id"])["titulo"] == "Liquidar sueldos"
    # dejar de repetir: este mes queda, enero no la trae
    F.baja_fija(u["adm@x"], r["id"])
    assert F.ver_mes(u["adm@x"], gid)["fijas"] == []
    _reloj(monkeypatch, dt.datetime(2027, 1, 3, 8, 0))
    assert F.generar_meses() == 0
    assert F.ver_mes(u["adm@x"], gid)["tareas"] == []
    assert len(F.ver_mes(u["adm@x"], gid, "2026-12")["tareas"]) == 1
    # todo queda en la auditoría
    from app.db import connect
    con = connect()
    acc = [r["accion"] for r in con.execute("SELECT accion FROM cr_auditoria")]
    con.close()
    assert {"Creó una tarea mensual", "Editó una tarea fija", "Dejó de repetir una tarea fija", "Armó las tareas del mes"} <= set(acc)


def test_permisos_tareas_fijas(adm):
    u, gid = adm
    with pytest.raises(PermissionDenied):
        F.crear_tarea_mes(u["ing@x"], gid, "2026-12", {"titulo": "x", "repetir": "si"})     # no es miembro
    with pytest.raises(PermissionDenied):
        F.ver_mes(u["ab@x"], gid)
    with pytest.raises(ValueError):
        F.crear_tarea_mes(u["adm@x"], gid, "2026-12", {"titulo": "x", "responsable": "ing@x", "repetir": "si"})  # responsable de otro grupo
    with pytest.raises(ValueError):
        F.crear_tarea_mes(u["adm@x"], gid, "2026-12", {"titulo": "x", "dia": 40, "repetir": "si"})
    # Gerencia puede aunque no sea miembro
    assert F.crear_tarea_mes(u["ger@x"], gid, "2026-12", {"titulo": "Cierre", "repetir": "si"})["tarea_id"]
    # quitar a alguien del grupo lo saca como responsable de las tareas fijas
    r = F.crear_tarea_mes(u["adm@x"], gid, "2026-12", {"titulo": "Pagos", "responsable": "adm2@x", "repetir": "si"})
    cronos.quitar_miembro(u["ger@x"], gid, "adm2@x")
    assert next(f for f in F.ver_mes(u["adm@x"], gid)["fijas"] if f["id"] == r["id"])["responsable"] is None


def test_tareas_fijas_de_proyecto(env):
    services, u, docs, data = env
    g = cronos.crear_grupo(u["ger@x"], "Ingeniería de producto")
    cronos.agregar_miembro(u["ger@x"], g["id"], "ing@x", lider=True)
    F.crear_fija(u["ing@x"], g["id"], "proyecto", {"titulo": "Lista de materiales", "prioridad": "alta", "dia": 7})
    F.crear_fija(u["ing@x"], g["id"], "proyecto", {"titulo": "Planos", "responsable": "ing@x"})
    baja = F.crear_fija(u["ing@x"], g["id"], "proyecto", {"titulo": "Vieja"})
    F.baja_fija(u["ing@x"], baja["id"])
    gr = cronos.obtener_grupo(u["ing@x"], g["id"])
    assert [f["titulo"] for f in gr["fijas_proyecto"]] == ["Lista de materiales", "Planos"]
    p = cronos.crear_proyecto(u["ing@x"], g["id"], "Tablero 400A")
    assert p["tareas_fijas"] == 2
    tareas = {t["titulo"]: t for t in cronos.obtener_proyecto(u["ing@x"], p["id"])["tareas"]}
    assert set(tareas) == {"Lista de materiales", "Planos"}
    hoy = cronos.ahora().date()
    assert tareas["Lista de materiales"]["vence"] == (hoy + dt.timedelta(days=7)).isoformat()
    assert tareas["Lista de materiales"]["prioridad"] == "alta" and tareas["Planos"]["responsable"] == "ing@x"
    # se puede crear un proyecto sin las tareas fijas
    p2 = cronos.crear_proyecto(u["ing@x"], g["id"], "Prototipo", con_fijas=False)
    assert p2["tareas_fijas"] == 0 and cronos.obtener_proyecto(u["ing@x"], p2["id"])["tareas"] == []
    # el tipo de un proyecto de ingeniería no genera meses
    assert F.generar_meses() == 0
    with pytest.raises(PermissionDenied):
        F.crear_fija(u["ab@x"], g["id"], "proyecto", {"titulo": "x"})


def test_api_tareas_del_mes(adm):
    u, gid = adm
    from app.router import dispatch
    from app.security import make_token
    tok = make_token("adm@x")
    st, r = dispatch("POST", f"/api/crono/grupos/{gid}/mes", body={"mes": "2026-12", "titulo": "Facturación", "repetir": "si", "dia": "10"}, token=tok)
    assert st == 200, r
    st, m = dispatch("GET", f"/api/crono/grupos/{gid}/mes", {"mes": "2026-12"}, token=tok)
    assert st == 200 and m["tareas"][0]["titulo"] == "Facturación"
    st, x = dispatch("PATCH", f"/api/crono/fijas/{r['id']}", body={"prioridad": "urgente"}, token=tok)
    assert st == 200
    assert dispatch("GET", "/api/crono/meses", token=tok)[1]["grupos"][0]["avance"]["total"] == 1
    assert dispatch("POST", f"/api/crono/fijas/{r['id']}/baja", body={}, token=tok)[0] == 200
    assert dispatch("GET", f"/api/crono/grupos/{gid}/mes", {"mes": "2026-1x"}, token=tok)[0] == 400
