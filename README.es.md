# GuanXiang · GuanXiang Open

> [中文](README.md) · [English](README.en.md) · [日本語](README.ja.md) · [Español](README.es.md) · [Français](README.fr.md) · [Deutsch](README.de.md)

> 主仓库 / Repository: [GitHub](https://github.com/wakeoncn/guanxiang) · Gitee 镜像 / Mirror: [gitee.com/wakeon/guanxiang](https://gitee.com/wakeon/guanxiang) · 文档 / Docs: [www.wakeon.cn/docs](https://www.wakeon.cn/docs/)

**Haga una pregunta a los datos en una frase y obtenga un informe de análisis listo para reenviar.**

GuanXiang es una plataforma empresarial de consulta de datos con IA que puede desplegarse
en modo privado: se conecta a las bases de datos existentes, permite formular preguntas en
lenguaje natural y genera automáticamente KPI, gráficos e informes listos para reenviar.
Todas las consultas son de solo lectura, los permisos se inyectan desde el servidor y todo
el proceso es auditable.

[English](README.en.md) · [Inicio rápido](docs/getting-started.es.md) · [Guía de configuración](docs/configuration.es.md) ·
[Demostración de los 8 dominios de datos](docs/demo-showcase.es.md) · [Edición comercial / Demostración en línea](https://www.wakeon.cn/)

![Página de inicio del portal web de consulta de datos](docs/assets/screens/web-home.webp)

## Capacidades principales

- **Consulta de datos en lenguaje natural**: tras elegir un dominio de datos, formule la
  pregunta directamente; la plataforma genera SQL de solo lectura, lo ejecuta y resume las conclusiones.
- **Informes y gráficos**: los resultados del análisis generan automáticamente gráficos e
  informes listos para reenviar; los fragmentos del informe se depuran según una lista de
  permitidos y se renderizan en un iframe `sandbox="allow-scripts"`; las cifras solo se
  derivan de los resultados de la consulta.
- **Conexión a cualquier base de datos**: MySQL/MariaDB, PostgreSQL, Oracle, SQL Server;
  SQLite admite consultas de demostración/archivo de solo lectura. El origen de datos se
  registra en «Incorporación de datos» del panel de administración y la contraseña no se
  guarda en la base de datos.
- **Capa semántica y permisos**: cuatro capas de defensa (lista blanca de tablas/columnas,
  validación AST de SQL, inyección del permiso a nivel de fila y auditoría completa);
  el árbol de organización admite cualquier profundidad, la identidad es «nodo de
  organización / uno mismo / completo» y también se puede autorizar por categoría.
- **Consola de administración**: dominios de datos, capa semántica, aprobación de propuestas
  de IA, usuarios y organización, reglas de permisos, claves de API, configuración de modelos
  de lenguaje, memoria de negocio y registros de auditoría.
- **Skill de análisis de solo lectura**: `skills/db-analysis` ofrece el circuito mínimo para
  que un asistente de IA invoque la interfaz de análisis mediante `dq.py`
  (la clave no entra en la conversación ni en el código).
- **Acceso a la edición comercial**: el pie de página incluye enlaces a la edición comercial
  y a los servicios de implementación de wakeon.cn.

> La edición de código abierto **no incluye** SSO de terceros ni las 8 bases de datos de
> demostración privadas. Las capturas y descripciones de los 8 dominios de datos están en
> [docs/demo-showcase.es.md](docs/demo-showcase.es.md); el entorno de demostración completo
> y los servicios de implementación están en [wakeon.cn](https://www.wakeon.cn/).

## Arquitectura

```text
┌──────────────────────────┐      ┌──────────────────────────┐
│ web/  React 问数端 5175   │      │ admin/ React 管理端 5174  │
└────────────┬─────────────┘      └────────────┬─────────────┘
             │ /api/web/*                       │ /api/admin/*
             └───────────────┬──────────────────┘
                             ▼
                ┌────────────────────────────┐
                │ backend/ FastAPI 8001      │
                │ 分析接口 / 管理接口 / Web   │
                │ 四层防线 + 审计 + 业务记忆  │
                └───────┬───────────┬────────┘
                        │           │
              ┌─────────▼───┐   ┌───▼──────────────┐
              │ 系统库       │   │ 业务查询源（只读）│
              │ SQLite/MySQL │   │ MySQL/PG/Oracle/ │
              │ /PostgreSQL  │   │ SQL Server/SQLite│
              └─────────────┘   └──────────────────┘
```

- **Dos identidades, dos entradas**: el panel de administración usa Bearer JWT; el portal
  web de consulta de datos usa JWT en cookie HttpOnly (`typ=web`, `aud=web`). Ninguna de
  las dos concede acceso a la otra.
- **El inicio de sesión web reutiliza las cuentas de administrador**: la cuenta debe estar
  vinculada a un usuario de negocio (`sys_admin_user.user_id` o coincidencia por teléfono
  con `sys_user`). El rol `web_user` solo puede iniciar sesión en el portal de consulta y
  no puede entrar en la consola de administración.
- **Los permisos solo se inyectan en el servidor**: sin identidad → `WHERE 1=0`; el permiso
  a nivel de fila se genera según nodo de organización/uno mismo/completo y las reglas de
  categoría; el SQL del llamador nunca es de confianza.
- **La salida de la IA es una propuesta**: los metadatos de IA y los resultados de
  reconocimiento de cargas no surten efecto hasta que un administrador los aprueba.

## Inicio rápido

Requisitos previos: Python 3.11+ y Node.js 20+.

```bash
# 1. 后端
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# 生成并填入 SESSION_SECRET / GUANXIANG_SECRET_KEY：
python -c "import secrets; print(secrets.token_hex(32))"

# 2. 初始化系统库（默认 SQLite，从空结构开始）
python scripts/init_system_db.py --driver sqlite --source none

# 3. 建第一个管理员（--full-access 同时创建业务身份；口令不回显）
ADMIN_PW='<强口令>' python scripts/create_admin.py \
  --username admin --password-env ADMIN_PW --full-access

# 4. 启动后端
python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

Abra otra ventana de terminal:

```bash
cd admin && npm install && npm run dev   # http://127.0.0.1:5174
cd web   && npm install && npm run dev   # http://127.0.0.1:5175
```

Inicie sesión en el panel de administración con `admin` y la contraseña del paso anterior.
En el portal web, use la misma cuenta (ya vinculada a la identidad de negocio); si necesita
un usuario de consulta independiente:

```bash
cd backend
U_PW='<问数用户口令>' python scripts/create_admin.py \
  --username analyst --password-env U_PW --role web_user --full-access
```

## Primera configuración

1. **Incorporación de datos**: en «Incorporación de datos» del panel de administración,
   registre MySQL/PostgreSQL/Oracle/SQL Server o un archivo SQLite de solo lectura; tras
   guardar, pruebe la conexión y vincule el dominio de datos. La contraseña puede usar la
   variable de entorno `secret_ref` o guardarse cifrada en el panel de administración
   (requiere `GUANXIANG_SECRET_KEY`).
2. **Capa semántica**: en «Dominios de datos y capa semántica», mantenga los metadatos de
   tablas/columnas y los criterios de los indicadores; los resultados de la extracción con
   IA entran primero en el «Centro de aprobaciones» y surten efecto tras la aprobación.
3. **Modelo de lenguaje**: en «Seguridad y auditoría → Modelo de lenguaje» del panel de
   administración, registre un endpoint compatible con OpenAI o Anthropic Messages; la
   clave solo se guarda como nombre de variable de entorno `LLM_<CODE>_API_KEY`.
4. **Permisos**: en «Reglas de permisos», configure el ámbito del usuario por nodo de
   organización/uno mismo/completo; si necesita permiso a nivel de fila, prepare la tabla
   `dim_scope_month` (estructura en la [guía de configuración](docs/configuration.es.md)).
5. **Consulta de datos**: en el portal web, elija el dominio de datos → formule la pregunta
   → consulte gráficos e informes → pregunte de nuevo o reenvíe.

Documentación detallada: [Guía de configuración](docs/configuration.es.md) · [Inicio desde cero](docs/getting-started.es.md).

## Demostración de los 8 grandes dominios de datos

Las capturas proceden del entorno de demostración comercial y son datos simulados; solo
sirven para mostrar métodos de análisis. La base de datos de demostración no se distribuye
con la edición de código abierto.

| # | Dominio de datos | Descripción |
|---|---|---|
| 01 | Eficacia del ecommerce | GMV, pedidos, ticket medio, estructura de plataformas, clientes nuevos y recurrentes, recompra y concentración por categoría/marca |
| 02 | Cadena de suministro | Compras, concentración de proveedores, inventario/DSI, inventario obsoleto, roturas de stock y cumplimiento |
| 03 | Eficacia comercial | Cumplimiento por organización/equipo, segmentación de clientes, embudo de oportunidades, visitas y cierres |
| 04 | Fabricación | Producción, OEE, rendimiento, paradas, mantenimiento y coste de materiales |
| 05 | Marketing y marca | ROI de medios, cuota de marca, SOV, precios de la competencia y eficiencia de campañas |
| 06 | Eficacia laboral | Duración de aprobaciones, cuellos de botella, cumplimiento de tareas, coste y rotación de personal |
| 07 | Finanzas y cobros | Antigüedad de saldos, vencimientos, DSO, atribución del margen bruto, gastos y flujo de caja |
| 08 | Canales y tiendas | Ventas por tienda/ventas por m², aperturas y cierres, rotación, promociones y conflictos de canal |

**Consulte todas las capturas y la descripción de cada dominio: [docs/demo-showcase.es.md](docs/demo-showcase.es.md)**.
Para obtener la base de datos de demostración completa de los 8 dominios, el despliegue
privado y el soporte de implementación, visite [wakeon.cn](https://www.wakeon.cn/).

![Panel de trabajo del panel de administración](docs/assets/screens/admin-dashboard.webp)

## Modelo de seguridad (resumen)

- El origen de consulta es de solo lectura; el SQL debe superar la validación AST y la
  lista blanca de tablas/columnas.
- El permiso a nivel de fila lo inyecta obligatoriamente el servidor; sin identidad válida
  → `WHERE 1=0`.
- El informe es contenido no confiable: depuración por lista de permitidos + nonce de CSP
  + iframe en sandbox.
- Las claves no llegan al frontend, al repositorio, a los registros, a los archivos
  exportados ni a las respuestas de la API; la contraseña del origen de datos puede
  almacenarse cifrada.
- Las respuestas de error incluyen de forma uniforme `detail` en chino, `error_code` y
  `request_id` para facilitar la trazabilidad.
- Para reportar problemas de seguridad, consulte [SECURITY.md](SECURITY.md).


## Desarrollo y verificación

```bash

# Build check
cd admin && npm run build
cd web   && npm run build

# 发布前配置体检（退出码 1 = 有阻断项）
cd backend && .venv/Scripts/python scripts/preflight.py --production
```

Guía de contribución: [CONTRIBUTING.md](CONTRIBUTING.md). Índice de documentación: [docs/README.md](docs/README.md).

## Licencia

[GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0).
Puede usarla, modificarla y desplegarla en modo privado libremente; si ofrece una versión
modificada como servicio de red, debe proporcionar el código fuente correspondiente según
la licencia. El software es gratuito; los servicios de implementación —instalación y
despliegue, incorporación de datos, modelado semántico, configuración de permisos y soporte
continuo— se ofrecen según necesidad ([wakeon.cn](https://www.wakeon.cn/)).

Copyright (C) 2026 GuanXiang (wakeon.cn).
