# Despliegue en Streamlit Community Cloud

Esta versión está adaptada para que `app_streamlit.py` pueda ejecutarse en Streamlit Cloud y levantar, dentro del mismo contenedor, los dos servidores MCP locales usados por el laboratorio:

- `mcp_datos.py` en `http://127.0.0.1:8000/mcp`
- `mcp_agente.py` en `http://127.0.0.1:8001/mcp`
- `app_streamlit.py` como interfaz pública de chat

## Archivos importantes

- `app_streamlit.py`: interfaz Streamlit y autoarranque de MCPs.
- `mcp_datos.py`: MCP de datos sobre SQLite.
- `mcp_agente.py`: MCP del agente en modo HTTP.
- `agent_core.py`: LangChain, OpenAI, memoria y trazabilidad.
- `data/ecommerce_orders_dataset.csv`: dataset base.
- `data/import_dataset_to_sqlite.py`: genera `data/ecommerce_orders.db` si no existe.
- `requirements.txt`: dependencias Python para Streamlit Cloud.
- `.streamlit/secrets.example.toml`: plantilla de secretos.

## Configuración de Secrets en Streamlit Cloud

En la app de Streamlit Cloud, abrir **Settings > Secrets** y pegar:

```toml
OPENAI_API_KEY = "sk-REEMPLAZAR_CON_TU_API_KEY"
OPENAI_MODEL = "gpt-5.4-nano"
DATA_MCP_URL = "http://127.0.0.1:8000/mcp"
AGENT_MCP_URL = "http://127.0.0.1:8001/mcp"
MEMORY_WINDOW_MESSAGES = "8"
AUTO_START_MCP = "true"
```

No subir `.env` ni `.streamlit/secrets.toml` al repositorio.

## Pasos de despliegue

1. Crear un repositorio en GitHub.
2. Subir el proyecto completo, excepto `.env`, `.venv`, `logs/` y `data/ecommerce_orders.db`.
3. Entrar a Streamlit Community Cloud.
4. Crear una nueva app conectando el repositorio de GitHub.
5. Seleccionar como archivo principal: `app_streamlit.py`.
6. Configurar los Secrets indicados arriba.
7. Deploy.

## Pruebas funcionales

Pregunta inicial:

```text
Busca clientes Premium y analiza al de mayor gasto.
```

Prueba de memoria:

```text
Ahora analiza su experiencia de compra.
```

La segunda pregunta debería interpretar `su` usando el mismo `session_id`.

## Ejecución local simplificada

Con esta adaptación ya no es obligatorio abrir tres terminales. Basta ejecutar:

```powershell
streamlit run app_streamlit.py
```

La app intentará generar SQLite y levantar los dos MCP automáticamente.

Si prefieres el modo manual de la clase, define en `.env`:

```env
AUTO_START_MCP=false
```

y ejecuta los servidores en terminales separadas.
