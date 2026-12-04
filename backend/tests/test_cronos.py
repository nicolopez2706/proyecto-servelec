"""Pruebas de Cronos: grupos, proyectos, tareas, cronómetro, correcciones con auditoría, informes y Excel."""
import base64
import datetime as dt
import io

import pytest
from openpyxl import load_workbook

from test_core import env  # noqa: F401
from app import cronos
from app.permissions import PermissionDenied


@pytest.fixture()
def cr(env):
    services, u, docs, data = env
    from app import db
    from app.security import hash_password
    con = db.connect()
    for e, n, r in [("col@x", "Carla", "Colaborador"), ("col2@x", "Diego", "Colaborador")]:
        con.execute("INSERT INTO users(email,name,role,pw_hash) VALUES(?,?,?,?)", (e, n, r, hash_password("clave1234")))
    con.commit(); con.close()
    for k in ("col@x", "col2@x"):
        u[k] = services.get_user(k)
    g = cronos.crear_grupo(u["ger@x"], "Ingeniería de producto", "Equipo de desarrollo")
    cronos.agregar_miembro(u["ger@x"], g["id"], "ing@x", lider=True)
    cronos.agregar_miembro(u["ger@x"], g["id"], "col@x")
    cronos.agregar_miembro(u["ing@x"], g["id"], "col2@x")          # un líder también suma colaboradores
    p = cronos.crear_proyecto(u["col@x"], g["id"], "Tablero 400A", cliente="Cliente SA", vence="2027-01-30")
    t1 = cronos.crear_tarea(u["col@x"], p["id"], "Planos eléctricos", responsable="col@x", prioridad="alta", estimado_h=4)
    t2 = cronos.crear_tarea(u["ing@x"], p["id"], "Lista de materiales")
    return u, g["id"], p["id"], t1["id"], t2["id"]


def _reg(email, tid, ini, fin):
    from app.db import connect
    con = connect()
    cur = con.execute("INSERT INTO cr_registros(tarea_id,email,inicio,fin,creado_en) VALUES(?,?,?,?,?)", (tid, email, ini, fin, ini))
    con.commit(); con.close()
    return cur.lastrowid


def test_permisos_basicos(cr):
    u, gid, pid, t1, t2 = cr
    with pytest.raises(PermissionDenied):
        cronos.crear_grupo(u["col@x"], "Otro")                   # solo Gerencia/Sistemas crean grupos
    with pytest.raises(PermissionDenied):
        cronos.crear_grupo(u["ing@x"], "Otro")
    with pytest.raises(PermissionDenied):
        cronos.obtener_proyecto(u["ab@x"], pid)                  # no es miembro
    with pytest.raises(ValueError):
        cronos.crear_grupo(u["sis@x"], "ingeniería DE producto")  # nombre repetido
    with pytest.raises(PermissionDenied):
        cronos.agregar_miembro(u["col@x"], gid, "ab@x")          # un colaborador no suma gente
    with pytest.raises(PermissionDenied):
        cronos.crear_proyecto(u["col@x"], gid, "Con tarifa", tarifa=100)   # la tarifa la carga Gerencia
    assert [g["nombre"] for g in cronos.listar_grupos(u["col@x"])] == ["Ingeniería de producto"]
    assert cronos.listar_grupos(u["ab@x"]) == []
    # el colaborador no ve el módulo de códigos
    from app.router import dispatch
    from app.security import make_token
    tok = make_token("col@x")
    assert dispatch("GET", "/api/orders", {}, {}, tok)[0] == 403
    st, me = dispatch("GET", "/api/me", {}, {}, tok)
    assert st == 200 and "crono" in me["perms"] and "view" not in me["perms"] and "Colaborador" in me["roles"]
    assert dispatch("GET", "/api/people", {}, {}, tok)[0] == 200


def test_cronometro_pausa_y_acumula(cr):
    u, gid, pid, t1, t2 = cr
    r = cronos.iniciar(u["col@x"], t1)
    assert r["estado_cambiado"] == ["tarea", "proyecto"]
    assert cronos.obtener_tarea(u["col@x"], t1)["estado"] == "en_proceso"
    assert cronos.obtener_proyecto(u["col@x"], pid)["estado"] == "en_proceso"
    assert cronos.iniciar(u["col@x"], t1)["ya_corria"]
    r = cronos.iniciar(u["col@x"], t2)                            # iniciar otra pausa la anterior
    assert r["pausada"]["tarea_id"] == t1
    assert cronos.obtener_tarea(u["col@x"], t2)["responsable"] == "col@x"   # sin responsable: la toma quien arranca
    res = cronos.resumen(u["col@x"])
    assert res["corriendo"]["tarea_id"] == t2
    cronos.pausar(u["col@x"])
    with pytest.raises(ValueError):
        cronos.pausar(u["col@x"])
    # pausa/reanuda = varios registros que se suman
    _reg("col@x", t1, "2026-11-02T09:00:00", "2026-11-02T10:30:00")
    _reg("col@x", t1, "2026-11-02T11:00:00", "2026-11-02T11:30:00")
    t = cronos.obtener_tarea(u["col@x"], t1)
    assert t["segundos"] >= 2 * 3600 and len(t["registros"]) == 3
    with pytest.raises(ValueError):
        cronos.iniciar(u["ger@x"], t1)                            # Gerencia no es miembro: tiene que sumarse


def test_estados_cierran_cronometros(cr):
    u, gid, pid, t1, t2 = cr
    cronos.iniciar(u["col@x"], t1)
    cronos.editar_tarea(u["col@x"], t1, {"estado": "completada"})
    assert cronos.resumen(u["col@x"])["corriendo"] is None
    with pytest.raises(ValueError):
        cronos.iniciar(u["col@x"], t1)
    with pytest.raises(ValueError):
        cronos.editar_tarea(u["col@x"], t1, {"estado": "volando"})
    cronos.iniciar(u["col2@x"], t2)
    r = cronos.editar_proyecto(u["ing@x"], pid, {"estado": "completado"})
    assert r["tareas_abiertas"] == 1 and cronos.resumen(u["col2@x"])["corriendo"] is None
    with pytest.raises(ValueError):
        cronos.crear_tarea(u["col@x"], pid, "Nueva")              # proyecto cerrado
    with pytest.raises(ValueError):
        cronos.editar_tarea(u["col@x"], t1, {"estado": "en_proceso"})


def test_derivar(cr):
    u, gid, pid, t1, t2 = cr
    cronos.iniciar(u["col@x"], t1)
    with pytest.raises(PermissionDenied):
        cronos.derivar(u["col2@x"], t1, "col2@x")                 # no es suya
    with pytest.raises(ValueError):
        cronos.derivar(u["col@x"], t1, "ab@x")                    # no es del grupo
    cronos.derivar(u["col@x"], t1, "col2@x", "Te la paso, yo sigo con otra")
    t = cronos.obtener_tarea(u["col2@x"], t1)
    assert t["responsable"] == "col2@x" and t["derivaciones"][0]["de"] == "col@x"
    assert cronos.resumen(u["col@x"])["corriendo"] is None        # a quien la derivó se le pausa
    assert cronos.resumen(u["col2@x"])["derivadas"][0]["tarea_id"] == t1
    cronos.derivar(u["ing@x"], t1, "col@x")                       # el líder puede derivar cualquiera
    cronos.derivar(u["col2@x"], t2, "col2@x")                     # una sin responsable se puede tomar
    assert cronos.obtener_tarea(u["col2@x"], t2)["responsable"] == "col2@x"


def test_correcciones_con_permiso_y_auditoria(cr):
    u, gid, pid, t1, t2 = cr
    cronos.iniciar(u["col@x"], t1)
    rid = cronos.obtener_tarea(u["col@x"], t1)["registros"][0]["id"]
    hace2 = (dt.datetime.now() - dt.timedelta(hours=2)).replace(microsecond=0).isoformat()
    with pytest.raises(PermissionDenied):                          # sin permiso no corrige ni sus propios tiempos
        cronos.corregir_registro(u["col@x"], rid, {"inicio": hace2, "motivo": "me olvidé"})
    with pytest.raises(PermissionDenied):
        cronos.dar_permiso(u["ing@x"], "col@x")                    # Ingeniería no da permisos
    cronos.dar_permiso(u["ger@x"], "col@x", True, (dt.date.today() + dt.timedelta(days=3)).isoformat())
    with pytest.raises(ValueError):
        cronos.corregir_registro(u["col@x"], rid, {"inicio": hace2, "motivo": ""})       # motivo obligatorio
    cronos.corregir_registro(u["col@x"], rid, {"inicio": hace2, "motivo": "lo arranqué tarde"})
    with pytest.raises(PermissionDenied):                          # con permiso, solo los propios
        cronos.cargar_registro(u["col@x"], t1, "2026-11-03T09:00", "2026-11-03T10:00", motivo="x x x", email="col2@x")
    nuevo = cronos.cargar_registro(u["col@x"], t1, "2026-11-03T09:00", "2026-11-03T10:00", motivo="no lo cronometré")
    with pytest.raises(ValueError):                                # superpuesto
        cronos.cargar_registro(u["col@x"], t2, "2026-11-03T09:30", "2026-11-03T11:00", motivo="otra vez")
    with pytest.raises(ValueError):                                # futuro
        cronos.cargar_registro(u["col@x"], t1, "2099-01-01T09:00", "2099-01-01T10:00", motivo="futuro")
    with pytest.raises(ValueError):                                # fin antes que inicio
        cronos.cargar_registro(u["col@x"], t1, "2026-11-04T10:00", "2026-11-04T09:00", motivo="al revés")
    # un gerente cierra el cronómetro que quedó corriendo de otra persona
    cronos.detener_de(u["ger@x"], "col@x", "Se lo olvidó corriendo")
    cronos.eliminar_registro(u["ger@x"], nuevo["id"], "Estaba duplicado")
    t = cronos.obtener_tarea(u["ger@x"], t1)
    assert any(r["eliminado"] for r in t["registros"])
    cronos.restaurar_registro(u["ger@x"], nuevo["id"], "No estaba duplicado")
    aud = cronos.auditoria(u["ger@x"], {"categoria": "tiempos"})["filas"]
    acciones = [a["accion"] for a in aud]
    for x in ("Corrigió un tiempo", "Cargó un tiempo a mano", "Pausó el cronómetro de otra persona", "Eliminó un tiempo",
              "Restauró un tiempo eliminado", "Dio permiso para corregir sus tiempos"):
        assert x in acciones, x
    corr = next(a for a in aud if a["accion"] == "Corrigió un tiempo")
    assert corr["antes"]["inicio"] != corr["despues"]["inicio"] and corr["motivo"] == "lo arranqué tarde"
    # un colaborador ve solo lo que lo afecta
    assert all("col2@x" in (a["persona"], a["por"]) for a in cronos.auditoria(u["col2@x"], {"categoria": "todo"})["filas"])
    assert any(a["accion"] == "Corrigió un tiempo" for a in cronos.auditoria(u["col@x"], {"categoria": "tiempos"})["filas"])
    cronos.dar_permiso(u["ger@x"], "col@x", False)
    with pytest.raises(PermissionDenied):
        cronos.cargar_registro(u["col@x"], t1, "2026-11-05T09:00", "2026-11-05T10:00", motivo="sin permiso")


def test_valores_e_informe(cr):
    u, gid, pid, t1, t2 = cr
    with pytest.raises(PermissionDenied):
        cronos.cargar_valor(u["ing@x"], "col@x", 1000)
    cronos.cargar_valor(u["ger@x"], "col@x", 1000, "2026-01-01")
    cronos.cargar_valor(u["ger@x"], "col@x", 2000, "2026-11-15")          # aumento: no cambia lo ya trabajado
    cronos.cargar_valor(u["sis@x"], "col2@x", 1500, "2026-01-01")
    cronos.editar_proyecto(u["ger@x"], pid, {"tarifa": 5000})
    _reg("col@x", t1, "2026-11-10T09:00:00", "2026-11-10T11:00:00")       # 2 h × 1000
    _reg("col@x", t1, "2026-11-20T09:00:00", "2026-11-20T10:00:00")       # 1 h × 2000
    _reg("col2@x", t2, "2026-11-20T09:00:00", "2026-11-20T09:30:00")      # 0,5 h × 1500
    f = {"desde": "2026-11-01", "hasta": "2026-11-30"}
    r = cronos.informe(u["ger@x"], f)
    assert r["totales"]["segundos"] == 3.5 * 3600
    assert r["totales"]["importe"] == 2 * 1000 + 2000 + 750
    assert r["totales"]["facturacion"] == 3.5 * 5000
    assert {x["label"]: x["segundos"] for x in r["tabla"]} == {"Carla": 3 * 3600, "Diego": 1800}
    r = cronos.informe(u["ger@x"], {**f, "agrupar": "dia"})
    assert [x["clave"] for x in r["tabla"]] == ["2026-11-10", "2026-11-20"]
    r = cronos.informe(u["ger@x"], {**f, "persona": "col2@x", "agrupar": "tarea"})
    assert r["totales"]["segundos"] == 1800
    # un colaborador ve solo lo suyo y sin importes; el líder ve todo su grupo
    r = cronos.informe(u["col@x"], f)
    assert r["totales"]["segundos"] == 3 * 3600 and "importe" not in r["totales"] and r["alcance"] == "propio"
    assert cronos.informe(u["ing@x"], f)["totales"]["segundos"] == 3.5 * 3600
    assert "tarifa" not in cronos.obtener_proyecto(u["col@x"], pid)
    with pytest.raises(ValueError):
        cronos.informe(u["ger@x"], {"desde": "2026-12-01", "hasta": "2026-11-01"})


def test_exportar_excel(cr):
    u, gid, pid, t1, t2 = cr
    cronos.cargar_valor(u["ger@x"], "col@x", 1000, "2026-01-01")
    _reg("col@x", t1, "2026-11-10T09:00:00", "2026-11-10T11:00:00")
    _reg("col2@x", t2, "2026-11-11T09:00:00", "2026-11-11T09:45:00")
    cronos.derivar(u["col@x"], t1, "col2@x")
    out = cronos.exportar(u["ger@x"], {"desde": "2026-11-01", "hasta": dt.date.today().isoformat()})
    wb = load_workbook(io.BytesIO(base64.b64decode(out["base64"])))
    assert wb.sheetnames == ["Informe", "Detalle"]
    ws = wb["Informe"]                                                   # agrupado por trabajador (por defecto)
    assert ws.cell(8, 1).value == "Trabajador" and "Período" in ws["A2"].value
    assert ws.cell(11, 1).value == "Total" and ws.cell(11, 2).value == "=SUM(B9:B10)" and ws.cell(11, 3).value == 1
    assert "Remuneración" in [c.value for c in ws[8]] and ws.cell(6, 1).value == dt.timedelta(hours=2.75) and ws.cell(6, 2).value == 2
    ws = wb["Detalle"]
    assert ws.cell(8, 1).value == "Total" and ws.max_row == 8
    # el filtro y la agrupación elegidos son los que salen
    out = cronos.exportar(u["ger@x"], {"desde": "2026-11-01", "hasta": "2026-11-30", "persona": "col@x", "agrupar": "tarea"})
    ws = load_workbook(io.BytesIO(base64.b64decode(out["base64"])))["Informe"]
    assert ws.cell(8, 1).value == "Tarea" and "Trabajador:" in ws["A2"].value and ws.cell(10, 1).value == "Total"
    # un colaborador baja su Excel sin importes
    out = cronos.exportar(u["col@x"], {"desde": "2026-11-01", "hasta": "2026-11-30"})
    wb = load_workbook(io.BytesIO(base64.b64decode(out["base64"])))
    assert "Remuneración" not in [c.value for c in wb["Informe"][8]] and wb["Detalle"].max_row == 7


def test_quitar_miembro_libera_tareas(cr):
    u, gid, pid, t1, t2 = cr
    cronos.iniciar(u["col@x"], t1)
    with pytest.raises(PermissionDenied):
        cronos.quitar_miembro(u["col2@x"], gid, "col@x")
    r = cronos.quitar_miembro(u["ing@x"], gid, "col@x")
    assert r["tareas_liberadas"] == 1
    assert cronos.resumen(u["col@x"])["corriendo"] is None
    assert cronos.obtener_tarea(u["ger@x"], t1)["responsable"] is None
    with pytest.raises(PermissionDenied):
        cronos.obtener_tarea(u["col@x"], t1)
    with pytest.raises(PermissionDenied):
        cronos.agregar_miembro(u["ing@x"], gid, "col@x", lider=True)       # un líder no nombra líderes
    cronos.editar_grupo(u["ger@x"], gid, {"archivado": True})
    assert cronos.listar_grupos(u["col2@x"]) == []


def test_rutas_http(cr):
    from app.router import dispatch
    from app.security import make_token
    u, gid, pid, t1, t2 = cr
    col, ger = make_token("col@x"), make_token("ger@x")
    assert dispatch("POST", f"/api/crono/tareas/{t1}/iniciar", {}, {}, col)[0] == 200
    st, r = dispatch("GET", "/api/crono/resumen", {}, {}, col)
    assert st == 200 and r["corriendo"]["tarea_id"] == t1
    assert dispatch("POST", "/api/crono/pausar", {}, {}, col)[0] == 200
    assert dispatch("POST", "/api/crono/grupos", {}, {"nombre": "X"}, col)[0] == 403
    assert dispatch("POST", "/api/crono/tareas", {}, {"proyecto_id": "abc", "titulo": "x"}, col)[0] == 400
    st, o = dispatch("GET", "/api/crono/opciones", {}, {}, ger)
    assert st == 200 and o["valores"] and o["grupos"][0]["id"] == gid
    st, x = dispatch("GET", "/api/crono/exportar", {"desde": "2026-11-01"}, {}, ger)
    assert st == 200 and x["name"].endswith(".xlsx")
    assert dispatch("GET", "/api/crono/informe", {"agrupar": "nada"}, {}, ger)[0] == 400
    assert dispatch("GET", "/api/crono/equipo", {}, {}, col)[0] == 403
    st, e = dispatch("GET", "/api/crono/equipo", {}, {}, ger)
    assert st == 200 and any(p["email"] == "col@x" for p in e["personas"])



def test_n8n_no_aparece_en_cronos(cr):
    u, gid, pid, t1, t2 = cr
    from app.db import connect as _c
    from app.permissions import SERVICE_ROLE
    con = _c()
    con.execute("INSERT INTO users(email,name,role,pw_hash) VALUES('n8n@x','Automatización',?,'x')", (SERVICE_ROLE,))
    con.commit(); con.close()
    g = cronos.obtener_grupo(u["ger@x"], gid)
    assert "n8n@x" not in [c["email"] for c in g["candidatos"]]
    assert "n8n@x" not in cronos.auditoria(u["ger@x"], {})["personas"]
    assert "n8n@x" not in [p["email"] for p in cronos.opciones(u["ger@x"])["personas"]]
    assert "n8n@x" not in [p["email"] for p in cronos.equipo(u["ger@x"])["personas"]]
    with pytest.raises(ValueError):
        cronos.agregar_miembro(u["ger@x"], gid, "n8n@x")
