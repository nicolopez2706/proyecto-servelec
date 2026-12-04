import sqlite3
from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT UNIQUE NOT NULL,
  name TEXT NOT NULL,
  role TEXT NOT NULL,
  pw_hash TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  must_change INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS login_fail (
  email TEXT NOT NULL,
  at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_login_fail ON login_fail(email, at);
CREATE TABLE IF NOT EXISTS orders (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  type TEXT NOT NULL,
  status TEXT NOT NULL,
  params TEXT NOT NULL,
  sim TEXT,
  result TEXT,
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  decided_by TEXT,
  decided_at TEXT
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  order_id INTEGER NOT NULL,
  at TEXT NOT NULL,
  by TEXT NOT NULL,
  text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL,
  by TEXT NOT NULL,
  action TEXT NOT NULL,
  target TEXT,
  detail TEXT
);
CREATE TABLE IF NOT EXISTS catalog (
  code TEXT PRIMARY KEY,
  desc TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT '',
  alts TEXT NOT NULL DEFAULT '[]',
  created_by TEXT,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  what TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'abierta',
  by TEXT NOT NULL,
  at TEXT NOT NULL,
  code TEXT,
  resolved_by TEXT,
  resolved_at TEXT,
  note TEXT
);
CREATE TABLE IF NOT EXISTS conv (
  key TEXT PRIMARY KEY,
  factor REAL NOT NULL,
  note TEXT,
  by TEXT,
  at TEXT
);

-- ================= Cronos: grupos de trabajo, proyectos, tareas y tiempos =================
CREATE TABLE IF NOT EXISTS cr_grupos (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  nombre TEXT NOT NULL UNIQUE COLLATE NOCASE,
  descripcion TEXT NOT NULL DEFAULT '',
  archivado INTEGER NOT NULL DEFAULT 0,
  creado_por TEXT NOT NULL,
  creado_en TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cr_miembros (
  grupo_id INTEGER NOT NULL REFERENCES cr_grupos(id),
  email TEXT NOT NULL,
  lider INTEGER NOT NULL DEFAULT 0,
  agregado_por TEXT NOT NULL,
  agregado_en TEXT NOT NULL,
  PRIMARY KEY (grupo_id, email)
);
CREATE TABLE IF NOT EXISTS cr_proyectos (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  grupo_id INTEGER NOT NULL REFERENCES cr_grupos(id),
  nombre TEXT NOT NULL,
  descripcion TEXT NOT NULL DEFAULT '',
  cliente TEXT NOT NULL DEFAULT '',
  estado TEXT NOT NULL DEFAULT 'planificado',
  vence TEXT,
  tarifa REAL,
  creado_por TEXT NOT NULL,
  creado_en TEXT NOT NULL,
  actualizado_en TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cr_tareas (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  proyecto_id INTEGER NOT NULL REFERENCES cr_proyectos(id),
  titulo TEXT NOT NULL,
  descripcion TEXT NOT NULL DEFAULT '',
  estado TEXT NOT NULL DEFAULT 'pendiente',
  prioridad TEXT NOT NULL DEFAULT 'media',
  responsable TEXT,
  vence TEXT,
  estimado_h REAL,
  creado_por TEXT NOT NULL,
  creado_en TEXT NOT NULL,
  actualizado_en TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cr_registros (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tarea_id INTEGER NOT NULL REFERENCES cr_tareas(id),
  email TEXT NOT NULL,
  inicio TEXT NOT NULL,
  fin TEXT,
  nota TEXT NOT NULL DEFAULT '',
  origen TEXT NOT NULL DEFAULT 'cronometro',
  editado INTEGER NOT NULL DEFAULT 0,
  eliminado INTEGER NOT NULL DEFAULT 0,
  creado_en TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_cr_reg_tarea ON cr_registros(tarea_id);
CREATE INDEX IF NOT EXISTS ix_cr_reg_email ON cr_registros(email, inicio);
-- una sola persona no puede tener dos cronómetros corriendo a la vez
CREATE UNIQUE INDEX IF NOT EXISTS ux_cr_corriendo ON cr_registros(email) WHERE fin IS NULL AND eliminado = 0;
CREATE TABLE IF NOT EXISTS cr_derivaciones (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tarea_id INTEGER NOT NULL REFERENCES cr_tareas(id),
  de TEXT,
  para TEXT NOT NULL,
  por TEXT NOT NULL,
  en TEXT NOT NULL,
  nota TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS cr_valores (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT NOT NULL,
  valor REAL NOT NULL,
  desde TEXT NOT NULL,
  cargado_por TEXT NOT NULL,
  cargado_en TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_cr_valores ON cr_valores(email, desde);
CREATE TABLE IF NOT EXISTS cr_permisos (
  email TEXT PRIMARY KEY,
  hasta TEXT,
  otorgado_por TEXT NOT NULL,
  otorgado_en TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cr_auditoria (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  en TEXT NOT NULL,
  por TEXT NOT NULL,
  accion TEXT NOT NULL,
  entidad TEXT NOT NULL,
  entidad_id INTEGER,
  persona TEXT,
  grupo_id INTEGER,
  proyecto_id INTEGER,
  tarea_id INTEGER,
  antes TEXT,
  despues TEXT,
  motivo TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_cr_aud ON cr_auditoria(en);
-- Tareas que se repiten: «mensual» (todos los meses, p. ej. Administración) o «proyecto» (se cargan en cada proyecto nuevo del grupo)
CREATE TABLE IF NOT EXISTS cr_plantillas (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  grupo_id INTEGER NOT NULL REFERENCES cr_grupos(id),
  tipo TEXT NOT NULL,
  titulo TEXT NOT NULL,
  descripcion TEXT NOT NULL DEFAULT '',
  responsable TEXT,
  prioridad TEXT NOT NULL DEFAULT 'media',
  estimado_h REAL,
  dia INTEGER,
  orden INTEGER NOT NULL DEFAULT 0,
  desde_mes TEXT,
  hasta_mes TEXT,
  activa INTEGER NOT NULL DEFAULT 1,
  creado_por TEXT NOT NULL,
  creado_en TEXT NOT NULL,
  actualizado_en TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_cr_plant ON cr_plantillas(grupo_id, tipo);
"""


def connect():
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(settings.db_path, timeout=15)      # si otra operación está escribiendo, espera en vez de fallar
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


def init_db():
    con = connect()
    con.executescript(SCHEMA)
    # Bases creadas antes de esta version: agregar lo que falta (sin tocar los datos existentes).
    cols = {r["name"] for r in con.execute("PRAGMA table_info(users)")}
    if "must_change" not in cols:
        con.execute("ALTER TABLE users ADD COLUMN must_change INTEGER NOT NULL DEFAULT 0")
    # Cronos: el «mes» de un proyecto mensual (AAAA-MM) y la tarea fija de la que salió cada tarea
    cols = {r["name"] for r in con.execute("PRAGMA table_info(cr_proyectos)")}
    if "mes" not in cols:
        con.execute("ALTER TABLE cr_proyectos ADD COLUMN mes TEXT")
    cols = {r["name"] for r in con.execute("PRAGMA table_info(cr_tareas)")}
    if "plantilla_id" not in cols:
        con.execute("ALTER TABLE cr_tareas ADD COLUMN plantilla_id INTEGER")
    # un solo «mes» por grupo, y una sola copia de cada tarea fija por proyecto (aunque dos pedidos lleguen a la vez)
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_cr_mes ON cr_proyectos(grupo_id, mes) WHERE mes IS NOT NULL")
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_cr_plant_tarea ON cr_tareas(proyecto_id, plantilla_id) WHERE plantilla_id IS NOT NULL")
    con.commit()
    con.close()
