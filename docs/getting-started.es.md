# Inicio desde cero

> [中文](getting-started.md) · [English](getting-started.en.md) · [日本語](getting-started.ja.md) · [Español](getting-started.es.md) · [Français](getting-started.fr.md) · [Deutsch](getting-started.de.md)

Este documento cubre la ruta más corta de «servidor vacío → poder iniciar sesión en el
panel de administración → poder consultar datos». El despliegue en producción y el
endurecimiento de seguridad se describen en [deployment.es.md](deployment.es.md) y
[configuration.es.md](configuration.es.md).

## 1. Requisitos previos

- Python 3.11+
- Node.js 20+ (requisito de Vite 7)
- Opcional: base de datos del sistema MySQL / PostgreSQL; orígenes de consulta de negocio
  MySQL / PostgreSQL / Oracle / SQL Server / SQLite

## 2. Backend

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

En `backend/.env`, configure como mínimo:

```ini
SESSION_SECRET=<64 位十六进制随机串>
GUANXIANG_SECRET_KEY=<64 位十六进制随机串>
```

Genere el valor:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

Inicialice la base de datos del sistema (SQLite por defecto, desde una estructura vacía):

```bash
python scripts/init_system_db.py --driver sqlite --source none
```

Cree el primer administrador (`--full-access` también crea y vincula la identidad de
negocio, lo que facilita el inicio de sesión en el portal de consulta):

```bash
ADMIN_PW='<强口令>' python scripts/create_admin.py \
  --username admin --password-env ADMIN_PW --full-access
```

Inícielo:

```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

Comprobación de estado:

```bash
curl http://127.0.0.1:8001/healthz
# {"status":"ok"}
```

## 3. Panel de administración y portal de consulta

```bash
# 另开命令行窗口
cd admin && npm install && npm run dev
# http://127.0.0.1:5174

# 再开一个命令行窗口
cd web && npm install && npm run dev
# http://127.0.0.1:5175
```

Inicie sesión en el panel de administración con `admin` y la contraseña. En el portal de
consulta, use la misma cuenta (`--full-access` ya vinculó la identidad de negocio). Si
necesita un usuario de consulta independiente:

```bash
cd backend
U_PW='<问数用户口令>' python scripts/create_admin.py \
  --username analyst --password-env U_PW --role web_user --full-access
```

`web_user` solo puede iniciar sesión en el portal de consulta y no puede entrar en la
consola de administración.

## 4. Conectar los primeros datos

1. Panel de administración → «Incorporación de datos» → Nuevo origen de datos.
   - MySQL/PostgreSQL/Oracle/SQL Server: indique una cuenta de solo lectura; la contraseña
     puede indicarse como nombre de variable de entorno `secret_ref` o guardarse
     directamente como texto cifrado (requiere `GUANXIANG_SECRET_KEY`).
   - SQLite: indique la ruta absoluta del archivo local de solo lectura (el controlador lo
     abre con `mode=ro`).
2. Probar conexión → Vincular dominio de datos.
3. En «Dominios de datos y capa semántica», mantenga los metadatos de tablas/columnas y los
   criterios de los indicadores.
4. En «Reglas de permisos», configure para el usuario el ámbito nodo de organización/uno
   mismo/completo (opcional, según necesidad).
5. En el portal web, elija el dominio de datos → formule la pregunta.

## 5. Configurar el modelo de lenguaje

Panel de administración → «Seguridad y auditoría → Modelo de lenguaje» → Nuevo:

- Proveedor: compatible con OpenAI / Anthropic Messages
- URL base y nombre del modelo
- Nombre de la variable de entorno de la clave (por defecto `LLM_<编码>_API_KEY`);
  introduzca el valor en `backend/.env`
- Tras guardar, pulse «Probar conexión» y luego «Activar»

Si no hay ningún modelo de lenguaje activo, el reconocimiento de cargas, la extracción
semántica y el análisis web no estarán disponibles, pero el panel de administración y las
consultas de solo lectura seguirán funcionando.

## 6. Preguntas frecuentes

- **Al iniciar sesión en el portal web aparece que no se ha habilitado el permiso de
  consulta de datos**: la cuenta no está vinculada a un usuario de negocio. Use
  `create_admin.py --role web_user --full-access` o indique en la cuenta del panel de
  administración un teléfono que coincida con `sys_user.phone`.
- **La consulta devuelve 503**: aún no se ha registrado un origen de consulta, o el origen
  está desactivado o falta la variable de entorno de la contraseña. Revíselo en
  «Incorporación de datos».
- **El informe no tiene gráficos**: confirme que existen los recursos de Chart.js en
  `backend/app/web_agent/assets/`.
- **Conflicto de puertos**: backend 8001, panel de administración 5174, portal de consulta
  5175; puede ajustarlos en `.env` y `vite.config.ts`.

Siguiente paso: [Guía de configuración](configuration.es.md) · [Demostración de los 8 dominios de datos](demo-showcase.es.md).
