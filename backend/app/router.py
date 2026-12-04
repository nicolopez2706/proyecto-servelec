"""Rutas de la API sin depender de ningun framework: dispatch(metodo, ruta, query, cuerpo, token).
FastAPI (main.py) y el servidor de prueba usan esta misma tabla."""
import re
import traceback

from . import assistant, cronos, cronos_fijas, engine, events, magnus, services
from .config import settings
from .permissions import PERMS, ROLES, PermissionDenied, require
from .security import make_token, read_token


def _id(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        raise ValueError("Falta elegir a qué corresponde (identificador inválido).")


class HttpError(Exception):
    def __init__(self, status, detail):
        self.status, self.detail = status, detail


def _perms(u):
    return [p for p, roles in PERMS.items() if u["role"] in roles]


def _login(u, m, q, b):
    try:
        user = services.authenticate(b.get("email", ""), b.get("password", ""))
    except services.LoginLocked as e:
        raise HttpError(429, str(e))
    if not user:
        raise HttpError(401, "Correo o clave incorrectos.")
    return {"token": make_token(user["email"]), "user": user, "perms": _perms(user), "read_only": settings.read_only}


def _health(u, m, q, b):
    require(u, "admin")
    exe = engine.find_soffice()
    return {"docs_root": str(settings.docs_root), "docs_root_exists": settings.docs_root.exists(),
            "data_dir": str(settings.data_dir), "libreoffice": exe, "read_only": settings.read_only, "n8n": {"configured": bool(settings.n8n_url), "secret": bool(settings.n8n_secret)}, "formatos": sorted(engine.EXTS)}


def _me(u, m, q, b):
    perms = _perms(u)
    return {"user": u, "perms": perms, "read_only": settings.read_only, "roles": ROLES,
            "warnings": engine.system_warnings(settings.docs_root, wait=False) if "view" in perms else []}


PUBLIC = {("POST", "/api/login")}
# Con la clave inicial o restablecida solo se puede ver quien es y cambiarla; todo lo demas se habilita al cambiarla.
SOLO_CAMBIAR_CLAVE = {("GET", "/api/me"), ("POST", "/api/me/password")}

ROUTES = [
    ("POST", r"/api/login", _login),
    ("GET", r"/api/me", _me),
    ("POST", r"/api/me/password", lambda u, m, q, b: services.change_password(u, b.get("current", ""), b.get("new", ""))),
    ("GET", r"/api/health", _health),
    ("POST", r"/api/events/test", lambda u, m, q, b: (require(u, "admin"), events.send_test(u["email"]))[1]),
    ("POST", r"/api/assistant", lambda u, m, q, b: assistant.handle(u, b)),
    ("GET", r"/api/people", lambda u, m, q, b: services.people(u)),
    ("GET", r"/api/codes", lambda u, m, q, b: services.catalog_list(u, q.get("q", ""))),
    ("POST", r"/api/codes", lambda u, m, q, b: services.generate_code(u, b.get("code"), b.get("desc"), b.get("kind", ""), b.get("alts"), b.get("request_id"))),
    ("GET", r"/api/codificacion/familias", lambda u, m, q, b: services.codif_familias(u)),
    ("POST", r"/api/codificacion/leer", lambda u, m, q, b: services.codif_leer(u, b.get("code", ""))),
    ("POST", r"/api/codificacion/generar", lambda u, m, q, b: services.codif_generar(u, b.get("familia", ""), b.get("valores"))),
    ("GET", r"/api/codes/([^/]+)", lambda u, m, q, b: services.code_info(u, m[0])),
    ("GET", r"/api/requests", lambda u, m, q, b: services.list_requests(u, q.get("status"))),
    ("POST", r"/api/requests", lambda u, m, q, b: services.request_code(u, b.get("what"), b.get("kind", ""))),
    ("POST", r"/api/requests/(\d+)/reject", lambda u, m, q, b: services.reject_request(u, int(m[0]), b.get("note", "")) or {"ok": True}),
    ("POST", r"/api/preview", lambda u, m, q, b: services.preview(u, b)),
    ("POST", r"/api/orders", lambda u, m, q, b: services.create_order(u, b.get("type", "codigo"), b.get("params", {}))),
    ("GET", r"/api/orders", lambda u, m, q, b: services.list_orders(u, q.get("status"))),
    ("GET", r"/api/orders/(\d+)", lambda u, m, q, b: services.get_order(u, int(m[0]))),
    ("POST", r"/api/orders/(\d+)/approve", lambda u, m, q, b: services.approve(u, int(m[0]), b.get("comment", ""), b.get("folders"))),
    ("POST", r"/api/orders/(\d+)/reject", lambda u, m, q, b: services.reject(u, int(m[0]), b.get("comment", ""))),
    ("POST", r"/api/orders/(\d+)/cancel", lambda u, m, q, b: services.cancel(u, int(m[0]))),
    ("POST", r"/api/orders/(\d+)/revert", lambda u, m, q, b: services.revert(u, int(m[0]))),
    ("GET", r"/api/conv", lambda u, m, q, b: services.list_conv(u)),
    ("GET", r"/api/conv/([^/]+)/([^/]+)", lambda u, m, q, b: services.get_conv(u, m[0], m[1])),
    ("GET", r"/api/search", lambda u, m, q, b: services.search(u, q.get("q", ""))),
    ("GET", r"/api/revisions", lambda u, m, q, b: services.revision_status(u)),
    ("GET", r"/api/cleanup/preview", lambda u, m, q, b: services.cleanup_preview(u)),
    ("POST", r"/api/cleanup", lambda u, m, q, b: services.run_cleanup(u, bool(b.get("dry_run", True)))),
    ("GET", r"/api/links", lambda u, m, q, b: services.links_report(u)),
    ("POST", r"/api/links/repair", lambda u, m, q, b: services.links_repair(u, bool(b.get("dry_run", True)))),
    ("GET", r"/api/magnus", lambda u, m, q, b: magnus.estado(u)),
    ("POST", r"/api/magnus/run", lambda u, m, q, b: magnus.ejecutar(u)),
    ("GET", r"/api/magnus/informe", lambda u, m, q, b: magnus.informe(u, q.get("name", ""))),
    ("GET", r"/api/changes", lambda u, m, q, b: services.changes_log(u, q.get("q", ""))),
    ("GET", r"/api/audit", lambda u, m, q, b: services.list_audit(u)),
    ("GET", r"/api/users", lambda u, m, q, b: services.list_users(u)),
    ("POST", r"/api/users", lambda u, m, q, b: services.create_user(u, b.get("email", ""), b.get("name", ""), b.get("role", ""), b.get("password", ""), bool(b.get("force_change")))),
    ("POST", r"/api/users/([^/]+)/reset", lambda u, m, q, b: services.reset_password(u, m[0], b.get("password", ""), bool(b.get("force_change")))),
    ("DELETE", r"/api/users/([^/]+)", lambda u, m, q, b: services.delete_user(u, m[0])),
    ("PATCH", r"/api/users/([^/]+)", lambda u, m, q, b: services.set_role(u, m[0], b.get("role"), b.get("active")) or {"ok": True}),
    # ---------------- Cronos: grupos, proyectos, tareas y tiempos
    ("GET", r"/api/crono/resumen", lambda u, m, q, b: cronos.resumen(u)),
    ("GET", r"/api/crono/opciones", lambda u, m, q, b: cronos.opciones(u)),
    ("GET", r"/api/crono/grupos", lambda u, m, q, b: cronos.listar_grupos(u, q.get("archivados") in ("1", "true"))),
    ("POST", r"/api/crono/grupos", lambda u, m, q, b: cronos.crear_grupo(u, b.get("nombre"), b.get("descripcion", ""))),
    ("GET", r"/api/crono/grupos/(\d+)", lambda u, m, q, b: cronos.obtener_grupo(u, int(m[0]))),
    ("PATCH", r"/api/crono/grupos/(\d+)", lambda u, m, q, b: cronos.editar_grupo(u, int(m[0]), b)),
    ("POST", r"/api/crono/grupos/(\d+)/miembros", lambda u, m, q, b: cronos.agregar_miembro(u, int(m[0]), b.get("email"), bool(b.get("lider")))),
    ("POST", r"/api/crono/grupos/(\d+)/miembros/quitar", lambda u, m, q, b: cronos.quitar_miembro(u, int(m[0]), b.get("email"))),
    ("POST", r"/api/crono/proyectos", lambda u, m, q, b: cronos.crear_proyecto(u, _id(b.get("grupo_id")), b.get("nombre"), b.get("descripcion", ""), b.get("cliente", ""), b.get("vence"), b.get("tarifa"), b.get("con_fijas", True) not in (False, "0", "no", "false"))),
    # tareas que se repiten: todos los meses (tareas del mes) o en cada proyecto nuevo del grupo
    ("GET", r"/api/crono/meses", lambda u, m, q, b: cronos_fijas.meses_resumen(u)),
    ("GET", r"/api/crono/grupos/(\d+)/mes", lambda u, m, q, b: cronos_fijas.ver_mes(u, int(m[0]), q.get("mes"))),
    ("POST", r"/api/crono/grupos/(\d+)/mes", lambda u, m, q, b: cronos_fijas.crear_tarea_mes(u, int(m[0]), b.get("mes"), b)),
    ("POST", r"/api/crono/fijas", lambda u, m, q, b: cronos_fijas.crear_fija(u, _id(b.get("grupo_id")), b.get("tipo"), b, b.get("repetir", "si"), b.get("mes"))),
    ("PATCH", r"/api/crono/fijas/(\d+)", lambda u, m, q, b: cronos_fijas.editar_fija(u, int(m[0]), b)),
    ("POST", r"/api/crono/fijas/(\d+)/baja", lambda u, m, q, b: cronos_fijas.baja_fija(u, int(m[0]), b.get("motivo", ""))),
    ("GET", r"/api/crono/proyectos/(\d+)", lambda u, m, q, b: cronos.obtener_proyecto(u, int(m[0]))),
    ("PATCH", r"/api/crono/proyectos/(\d+)", lambda u, m, q, b: cronos.editar_proyecto(u, int(m[0]), b)),
    ("POST", r"/api/crono/tareas", lambda u, m, q, b: cronos.crear_tarea(u, _id(b.get("proyecto_id")), b.get("titulo"), b.get("descripcion", ""), b.get("responsable"), b.get("vence"), b.get("prioridad", "media"), b.get("estimado_h"))),
    ("GET", r"/api/crono/tareas/(\d+)", lambda u, m, q, b: cronos.obtener_tarea(u, int(m[0]))),
    ("PATCH", r"/api/crono/tareas/(\d+)", lambda u, m, q, b: cronos.editar_tarea(u, int(m[0]), b)),
    ("POST", r"/api/crono/tareas/(\d+)/derivar", lambda u, m, q, b: cronos.derivar(u, int(m[0]), b.get("para"), b.get("nota", ""))),
    ("POST", r"/api/crono/tareas/(\d+)/iniciar", lambda u, m, q, b: cronos.iniciar(u, int(m[0]))),
    ("POST", r"/api/crono/pausar", lambda u, m, q, b: cronos.pausar(u)),
    ("POST", r"/api/crono/detener", lambda u, m, q, b: cronos.detener_de(u, b.get("email"), b.get("motivo", ""))),
    ("POST", r"/api/crono/registros", lambda u, m, q, b: cronos.cargar_registro(u, _id(b.get("tarea_id")), b.get("inicio"), b.get("fin"), b.get("nota", ""), b.get("motivo", ""), b.get("email"))),
    ("PATCH", r"/api/crono/registros/(\d+)", lambda u, m, q, b: cronos.corregir_registro(u, int(m[0]), b)),
    ("POST", r"/api/crono/registros/(\d+)/eliminar", lambda u, m, q, b: cronos.eliminar_registro(u, int(m[0]), b.get("motivo", ""))),
    ("POST", r"/api/crono/registros/(\d+)/restaurar", lambda u, m, q, b: cronos.restaurar_registro(u, int(m[0]), b.get("motivo", ""))),
    ("GET", r"/api/crono/equipo", lambda u, m, q, b: cronos.equipo(u)),
    ("POST", r"/api/crono/valores", lambda u, m, q, b: cronos.cargar_valor(u, b.get("email"), b.get("valor"), b.get("desde"))),
    ("GET", r"/api/crono/valores/([^/]+)", lambda u, m, q, b: cronos.historial_valores(u, m[0])),
    ("POST", r"/api/crono/permisos", lambda u, m, q, b: cronos.dar_permiso(u, b.get("email"), b.get("activo", True) is not False, b.get("hasta"))),
    ("GET", r"/api/crono/informe", lambda u, m, q, b: cronos.informe(u, q)),
    ("GET", r"/api/crono/exportar", lambda u, m, q, b: cronos.exportar(u, q)),
    ("GET", r"/api/crono/auditoria", lambda u, m, q, b: cronos.auditoria(u, q)),
]
_COMPILED = [(meth, re.compile("^" + pat + "$"), fn) for meth, pat, fn in ROUTES]


def dispatch(method, path, query=None, body=None, token=None):
    """Devuelve (status_http, objeto_json)."""
    query, body = query or {}, body or {}
    path = path.rstrip("/") or "/"
    try:
        matched = None
        for meth, rx, fn in _COMPILED:
            m = rx.match(path)
            if m and meth == method:
                matched = (fn, m.groups())
                break
            if m:
                matched = matched or "method"
        if matched is None:
            raise HttpError(404, "Ruta inexistente.")
        if matched == "method":
            raise HttpError(405, "Método no permitido.")
        fn, groups = matched
        user = None
        if (method, path) not in PUBLIC:
            email = read_token(token) if token else None
            user = services.get_user(email) if email else None
            if not user:
                raise HttpError(401, "Ingresá de nuevo.")
            if user.get("must_change") and (method, path) not in SOLO_CAMBIAR_CLAVE:
                raise HttpError(403, "Tenés que cambiar tu clave antes de seguir.")
        return 200, fn(user, groups, query, body)
    except HttpError as e:
        return e.status, {"detail": e.detail}
    except PermissionDenied as e:
        return 403, {"detail": str(e)}
    except LookupError as e:
        return 404, {"detail": str(e)}
    except ValueError as e:
        return 400, {"detail": str(e)}
    except Exception as e:  # error inesperado: se informa sin tirar el servidor
        traceback.print_exc()
        return 500, {"detail": f"Error interno: {type(e).__name__}: {e}"}
