"""
Retención de archivos: cada elemento descargado tiene su propio contador, que se
reinicia cada vez que se abre o descarga. Solo se elimina cuando llega a 0.

Un "elemento" es un archivo suelto o una playlist (su carpeta y su ZIP comparten contador).
Estructura en disco: DOWNLOAD_FOLDER/<grupo>/<elemento>
"""
import logging
import os
import shutil
import time
from typing import List, Tuple

logger = logging.getLogger(__name__)

DOWNLOAD_FOLDER = '/app/downloads'
EXPIRATION_TIME = 4 * 3600  # 4 horas
HISTORY_FILENAME = 'history.json'


def _linked_paths(path: str) -> List[str]:
    """Retorna las rutas que comparten contador con `path` (carpeta de playlist y su ZIP)."""
    paths = [path]
    if os.path.isdir(path):
        if os.path.isfile(path + '.zip'):
            paths.append(path + '.zip')
    elif path.endswith('.zip') and os.path.isdir(path[:-4]):
        paths.append(path[:-4])
    return paths


def _last_activity(path: str) -> float:
    """Fecha más reciente entre `path`, su contenido y los elementos que comparten contador."""
    latest = 0.0
    for linked in _linked_paths(path):
        latest = max(latest, os.stat(linked).st_mtime)
        for dirpath, _, filenames in os.walk(linked):
            for name in filenames:
                try:
                    latest = max(latest, os.stat(os.path.join(dirpath, name)).st_mtime)
                except FileNotFoundError:
                    continue  # p. ej. un .part renombrado durante la descarga
    return latest


def get_expires_at(path: str) -> float:
    """Retorna el timestamp en el que expira un elemento."""
    return _last_activity(path) + EXPIRATION_TIME


def refresh(path: str) -> float:
    """
    Reinicia el contador de un elemento, sin límite de veces.

    Args:
        path: Ruta absoluta de un archivo, una playlist o un archivo dentro de ella

    Returns:
        Nuevo timestamp de expiración
    """
    os.utime(path, None)
    return get_expires_at(path)


def _size(path: str) -> int:
    if os.path.isfile(path):
        return os.path.getsize(path)
    return sum(
        os.path.getsize(os.path.join(dirpath, name))
        for dirpath, _, filenames in os.walk(path)
        for name in filenames
    )


def _remove_if_expired(path: str) -> int:
    """Elimina un elemento expirado y retorna los bytes liberados (-1 si sigue vigente)."""
    if get_expires_at(path) > time.time():
        return -1

    freed = 0
    for linked in _linked_paths(path):
        size = _size(linked)
        if os.path.isdir(linked):
            shutil.rmtree(linked)
        else:
            os.remove(linked)
        freed += size
        logger.info(f"[CLEANUP] Elemento expirado eliminado: {os.path.relpath(linked, DOWNLOAD_FOLDER)}")
    return freed


def remove_expired() -> Tuple[int, int, List[str]]:
    """
    Elimina los elementos cuyo contador llegó a 0, revisando cada uno por separado.

    Returns:
        (elementos eliminados, bytes liberados, errores)
    """
    deleted = 0
    freed = 0
    errors = []

    def _check(path: str):
        nonlocal deleted, freed
        try:
            size = _remove_if_expired(path)
            if size >= 0:
                deleted += 1
                freed += size
        except FileNotFoundError:
            pass  # Ya eliminado (p. ej. junto con su ZIP o desde la web)
        except Exception as e:
            errors.append(f"{os.path.relpath(path, DOWNLOAD_FOLDER)}: {e}")

    for name in os.listdir(DOWNLOAD_FOLDER):
        group_path = os.path.join(DOWNLOAD_FOLDER, name)
        if not os.path.isdir(group_path):
            _check(group_path)
            continue

        try:
            for item in os.listdir(group_path):
                if item != HISTORY_FILENAME:
                    _check(os.path.join(group_path, item))

            # Un grupo sin archivos se elimina cuando lleva EXPIRATION_TIME sin cambios
            is_empty = set(os.listdir(group_path)) <= {HISTORY_FILENAME}
            if is_empty and time.time() - os.stat(group_path).st_mtime > EXPIRATION_TIME:
                shutil.rmtree(group_path)
                logger.info(f"[CLEANUP] Grupo vacío eliminado: {name}")
        except FileNotFoundError:
            continue
        except Exception as e:
            errors.append(f"{name}: {e}")

    return deleted, freed, errors
