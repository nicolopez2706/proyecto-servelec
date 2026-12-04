"""Roles y permisos del Portal SERVELEC.

El portal tiene dos módulos:
  - Códigos y documentación (cambios de código en planillas, revisiones, Magnus...): solo las áreas técnicas.
  - Cronos: grupos de trabajo, proyectos, tareas del mes y cronómetro de tiempos: todas las áreas.

«Administración» y «Colaborador» entran solo a Cronos: no ven el módulo de códigos ni la documentación."""

DOC_ROLES = ["Abastecimiento", "Ingeniería", "Gerencia", "Sistemas"]      # áreas que usan el módulo de códigos
CRONO_ONLY_ROLES = ["Administración", "Colaborador"]                          # áreas que solo usan Cronos
ROLES = DOC_ROLES + CRONO_ONLY_ROLES                                         # todas las áreas que se pueden asignar

# Usuario de servicio (n8n, asistente): puede mirar, pedir cambios y avisar codigos que faltan. Nunca aprueba, revierte ni administra.
SERVICE_ROLE = "Automatización"

PERMS = {
    # ---- módulo Códigos y documentación
    "view": DOC_ROLES + [SERVICE_ROLE],
    "create": DOC_ROLES + [SERVICE_ROLE],
    "request": ["Abastecimiento", "Sistemas", SERVICE_ROLE],          # avisar que falta un codigo
    "codegen": ["Ingeniería", "Sistemas"],              # generar codigos
    "approve": ["Ingeniería", "Gerencia", "Sistemas"],
    "pickfolders": ["Ingeniería", "Gerencia", "Sistemas"],
    "retry": ["Ingeniería", "Gerencia", "Sistemas"],
    "revert": ["Gerencia", "Sistemas"],
    "revs": ["Ingeniería", "Gerencia", "Sistemas"],
    "cleanup": ["Ingeniería", "Sistemas"],
    "cleanup_view": ["Ingeniería", "Sistemas", SERVICE_ROLE],        # solo mirar que habria para limpiar (n8n lo usa cada semana)
    "magnus": DOC_ROLES + [SERVICE_ROLE],
    "magnus_run": ["Ingeniería", "Sistemas", SERVICE_ROLE],      # n8n lo ejecuta cada semana
    "magnus_alta": ["Abastecimiento", "Ingeniería", "Sistemas"],
    "audit": ["Gerencia", "Sistemas"],
    "links": ["Ingeniería", "Gerencia", "Sistemas"],    # ver el estado de los accesos directos
    "links_fix": ["Sistemas"],                           # repararlos
    # ---- módulo Cronos (tiempos y proyectos)
    "crono": list(ROLES),                                # usar el cronómetro en los grupos donde es miembro
    "crono_admin": ["Gerencia", "Sistemas"],             # crear grupos, sumar colaboradores, corregir tiempos de todos, auditoría
    "crono_valores": ["Gerencia", "Sistemas"],           # valor hora de cada persona, importes y facturación
    # ---- administración
    "admin": ["Sistemas"],
}


class PermissionDenied(Exception):
    pass


def can(role, perm):
    return role in PERMS.get(perm, [])


def require(user, perm):
    if not user or not can(user["role"], perm):
        raise PermissionDenied(f"Tu área ({user['role'] if user else '—'}) no tiene permiso para esto.")
