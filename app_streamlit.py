"""
Cliente Streamlit del MCP del agente.

Esta aplicación NO contiene el LLM ni las consultas SQL.
Es un cliente que consume mcp_agente.py por HTTP y hace visible:
- el chat;
- la session_id;
- la memoria de corto plazo;
- las herramientas invocadas.

Adaptación para despliegue en Streamlit Community Cloud:
- lee secretos desde st.secrets y/o variables de entorno;
- crea la base SQLite desde el CSV si todavía no existe;
- levanta automáticamente, dentro del mismo contenedor, los servidores MCP
  locales mcp_datos.py y mcp_agente.py cuando no estén activos.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv
from langchain_mcp_adapters.client import MultiServerMCPClient

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "data" / "ecommerce_orders.db"
CSV_PATH = BASE_DIR / "data" / "ecommerce_orders_dataset.csv"
IMPORT_SCRIPT = BASE_DIR / "data" / "import_dataset_to_sqlite.py"
LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)

load_dotenv()


def cargar_configuracion_desde_secrets() -> None:
    """Copia secretos de Streamlit Cloud hacia os.environ.

    En local se sigue usando .env. En Streamlit Cloud, los valores se configuran
    desde Settings > Secrets y se exponen aquí mediante st.secrets.
    """
    for key in [
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
        "DATA_MCP_URL",
        "AGENT_MCP_URL",
        "MEMORY_WINDOW_MESSAGES",
        "MCP_AGENT_TRANSPORT",
        "AUTO_START_MCP",
    ]:
        try:
            if key in st.secrets and str(st.secrets[key]).strip():
                os.environ[key] = str(st.secrets[key]).strip()
        except Exception:
            # st.secrets puede no existir en ejecución local sin archivo secrets.toml.
            pass


cargar_configuracion_desde_secrets()

# Para despliegue Cloud conviene que Streamlit auto-levante sus MCP locales.
AUTO_START_MCP = os.getenv("AUTO_START_MCP", "true").lower() in {"1", "true", "yes", "si", "sí"}
DATA_MCP_URL = os.getenv("DATA_MCP_URL", "http://127.0.0.1:8000/mcp")
AGENT_MCP_URL = os.getenv("AGENT_MCP_URL", "http://127.0.0.1:8001/mcp")


def puerto_activo(host: str, port: int, timeout: float = 1.0) -> bool:
    """Retorna True si un puerto local está escuchando."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def esperar_puerto(host: str, port: int, segundos: int = 30) -> bool:
    """Espera hasta que un servidor local abra el puerto indicado."""
    fin = time.time() + segundos
    while time.time() < fin:
        if puerto_activo(host, port):
            return True
        time.sleep(0.5)
    return False


def tail_log(path: Path, max_chars: int = 2000) -> str:
    if not path.exists():
        return ""
    contenido = path.read_text(encoding="utf-8", errors="replace")
    return contenido[-max_chars:]


def crear_sqlite_si_no_existe() -> None:
    """Genera la base SQLite a partir del CSV cuando se despliega desde cero."""
    if DB_PATH.exists():
        return
    if not CSV_PATH.exists():
        raise FileNotFoundError(f"No existe el CSV requerido: {CSV_PATH}")
    if not IMPORT_SCRIPT.exists():
        raise FileNotFoundError(f"No existe el importador SQLite: {IMPORT_SCRIPT}")

    proceso = subprocess.run(
        [sys.executable, str(IMPORT_SCRIPT)],
        cwd=str(BASE_DIR),
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proceso.returncode != 0:
        raise RuntimeError(
            "No se pudo crear ecommerce_orders.db desde el CSV.\n"
            f"STDOUT:\n{proceso.stdout}\n\nSTDERR:\n{proceso.stderr}"
        )


def iniciar_proceso(nombre: str, archivo: str, puerto: int, env_extra: dict[str, str] | None = None) -> subprocess.Popen:
    """Inicia un servidor MCP local y espera a que abra su puerto."""
    if puerto_activo("127.0.0.1", puerto):
        # El servidor ya estaba levantado; se devuelve un dummy conceptual.
        return None  # type: ignore[return-value]

    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)

    log_path = LOG_DIR / f"{nombre}.log"
    log_file = log_path.open("a", encoding="utf-8")

    proc = subprocess.Popen(
        [sys.executable, str(BASE_DIR / archivo)],
        cwd=str(BASE_DIR),
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        text=True,
    )

    if not esperar_puerto("127.0.0.1", puerto, segundos=30):
        proc.terminate()
        raise RuntimeError(
            f"{nombre} no abrió el puerto {puerto}. Último log:\n{tail_log(log_path)}"
        )
    return proc


@st.cache_resource(show_spinner=False)
def preparar_servicios_mcp() -> dict:
    """Prepara SQLite y servidores MCP una sola vez por proceso Streamlit."""
    crear_sqlite_si_no_existe()

    procesos = {}
    if AUTO_START_MCP:
        procesos["mcp_datos"] = iniciar_proceso("mcp_datos", "mcp_datos.py", 8000)
        procesos["mcp_agente"] = iniciar_proceso(
            "mcp_agente",
            "mcp_agente.py",
            8001,
            env_extra={"MCP_AGENT_TRANSPORT": "http"},
        )

    return {
        "auto_start": AUTO_START_MCP,
        "data_mcp_activo": puerto_activo("127.0.0.1", 8000),
        "agent_mcp_activo": puerto_activo("127.0.0.1", 8001),
        "db_existe": DB_PATH.exists(),
        "procesos": procesos,
    }


def normalizar_respuesta_mcp(raw) -> dict:
    """Convierte la respuesta del adaptador MCP a dict.

    Según la versión de FastMCP/langchain-mcp-adapters, una tool puede devolver
    dict directo, string JSON o lista de bloques de contenido con atributo text.
    """
    if isinstance(raw, dict):
        return raw

    if isinstance(raw, str):
        return json.loads(raw)

    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                if "respuesta" in item:
                    return item
                texto = item.get("text") or item.get("content")
                if texto:
                    if isinstance(texto, dict):
                        return texto
                    return json.loads(texto)

            texto = getattr(item, "text", None) or getattr(item, "content", None)
            if texto:
                if isinstance(texto, dict):
                    return texto
                return json.loads(texto)

    raise TypeError(f"Formato de respuesta MCP no esperado: {type(raw)} -> {raw}")


async def llamar_agente(mensaje: str) -> dict:
    client = MultiServerMCPClient(
        {"agente": {"transport": "http", "url": AGENT_MCP_URL}}
    )
    tools = await client.get_tools()
    tool_by_name = {tool.name: tool for tool in tools}
    tool = tool_by_name["resolver_consulta_ecommerce"]

    raw_result = await tool.ainvoke({
        "mensaje": mensaje,
        "session_id": st.session_state.session_id,
        "canal": "streamlit",
    })
    return normalizar_respuesta_mcp(raw_result)


st.set_page_config(page_title="E-commerce Agent MCP", page_icon="🛒", layout="wide")
st.title("🛒 Agente e-commerce: Streamlit como cliente MCP")
st.caption("La UI consume el MCP del agente; el agente consume el MCP de datos.")

try:
    estado_servicios = preparar_servicios_mcp()
except Exception as exc:
    st.error(f"No se pudieron preparar los servicios MCP: {exc}")
    st.stop()

if "session_id" not in st.session_state:
    st.session_state.session_id = f"streamlit-{uuid.uuid4().hex[:10]}"
if "messages" not in st.session_state:
    st.session_state.messages = []
if "last_result" not in st.session_state:
    st.session_state.last_result = None

with st.sidebar:
    st.header("Sesión y memoria")
    st.code(st.session_state.session_id)
    st.write("La misma `session_id` mantiene la conversación dentro del proceso del agente.")
    if st.button("Nueva conversación"):
        st.session_state.session_id = f"streamlit-{uuid.uuid4().hex[:10]}"
        st.session_state.messages = []
        st.session_state.last_result = None
        st.rerun()

    st.divider()
    st.subheader("Servicios")
    st.write("Auto-start MCP:", "Activo" if estado_servicios["auto_start"] else "Inactivo")
    st.write("SQLite:", "OK" if estado_servicios["db_existe"] else "No encontrada")
    st.write("MCP datos 8000:", "Activo" if estado_servicios["data_mcp_activo"] else "Inactivo")
    st.write("MCP agente 8001:", "Activo" if estado_servicios["agent_mcp_activo"] else "Inactivo")

    st.divider()
    st.write("Servidor esperado:")
    st.code(AGENT_MCP_URL)

    if not os.getenv("OPENAI_API_KEY"):
        st.warning("Falta OPENAI_API_KEY. Configúrala en Streamlit Secrets o en .env local.")

for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        st.markdown(message["content"])

prompt = st.chat_input("Ej.: Busca clientes Premium y analiza al de mayor gasto.")
if prompt:
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        with st.spinner("El cliente MCP consulta al agente..."):
            try:
                result = asyncio.run(llamar_agente(prompt))
                answer = result.get("respuesta", "El agente no devolvió el campo 'respuesta'.")
                st.markdown(answer)
                st.session_state.last_result = result
                st.session_state.messages.append({"role": "assistant", "content": answer})
            except Exception as exc:
                st.error(f"No fue posible consultar el agente: {exc}")
                st.info(
                    "Verifica OPENAI_API_KEY, que la base SQLite exista y que los MCP locales "
                    "estén activos en los puertos 8000 y 8001."
                )

if st.session_state.last_result:
    result = st.session_state.last_result
    left, right = st.columns(2)
    with left:
        st.subheader("Memoria de corto plazo")
        st.json(result.get("memoria", {}))
        st.caption(
            "Al cambiar la sesión se parte con memoria vacía. "
            "Al reiniciar mcp_agente.py, todas las memorias en RAM se eliminan."
        )
    with right:
        st.subheader("Traza de orquestación")
        st.json(result.get("traza", []))

    with st.expander("Historial visible enviado por el agente"):
        st.json(result.get("historial_visible", []))
