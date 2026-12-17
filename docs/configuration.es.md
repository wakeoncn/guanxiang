# Guía de configuración

> [中文](configuration.md) · [English](configuration.en.md) · [日本語](configuration.ja.md) · [Español](configuration.es.md) · [Français](configuration.fr.md) · [Deutsch](configuration.de.md)

Este documento sigue el orden «base de datos del sistema → origen de datos → modelo de
lenguaje → cuentas → permisos → publicidad → producción». Todas las claves se guardan solo
mediante variables de entorno o cifradas en el panel de administración, y nunca se escriben
en el código fuente, los registros ni las respuestas de la API.

## 1. Base de datos del sistema

La base de datos del sistema `guanxiang_sys` almacena metadatos, permisos, sesiones,
auditoría, memoria de negocio y tareas web.

| Controlador | Descripción |
|---|---|
| `sqlite` (predeterminado) | Archivo único; adecuado para entornos locales o de pequeña escala. En producción, colóquelo en un directorio persistente y haga copias de seguridad periódicas. |
| `mysql` | Requiere la información de conexión completa; la estructura se crea con `scripts/apply_base_schema.py` + `scripts/apply_migrations.py`. |
| `postgresql` | Requiere host/user/db/password; la estructura se crea con `scripts/init_system_db.py --driver postgresql`. |

Inicialización (base SQLite vacía):

```bash
cd backend
python scripts/init_system_db.py --driver sqlite --source none
```

Claves principales de `backend/.env`:

```ini
GUANXIANG_SYS_DRIVER=sqlite
GUANXIANG_SYS_PATH=            # 空=backend/dev/guanxiang_sys.sqlite
SESSION_SECRET=<随机串>
GUANXIANG_SECRET_KEY=<随机串>
```

## 2. Origen de datos de negocio

En tiempo de ejecución solo se conecta a los orígenes de consulta registrados en
«Incorporación de datos» y **no** recurre a las antiguas variables de conexión de `.env`.

Compatibilidad:

| Controlador | Uso | Notas |
|---|---|---|
| MySQL / MariaDB | Remoto de solo lectura | Se recomienda una cuenta de solo lectura |
| PostgreSQL | Remoto de solo lectura | `sslmode` configurable |
| Oracle | Remoto de solo lectura | modo thin |
| SQL Server | Remoto de solo lectura | pymssql |
| SQLite | Archivo local de solo lectura | `mode=ro`; no admite cargas |

Pasos:

1. Panel de administración → «Incorporación de datos» → Nuevo.
2. Indique host/puerto/usuario/nombre de la base de datos; para la contraseña, elija una de
   las dos opciones:
   - **Referencia a variable de entorno**: indique `secret_ref` (por ejemplo,
     `DS_SALES_PASSWORD`) y defina una variable con el mismo nombre en `.env`;
   - **Cifrado en el panel de administración**: introduzca la contraseña directamente; el
     servidor la cifra con AES-256-GCM usando `GUANXIANG_SECRET_KEY` antes de guardarla.
3. Probar conexión → Guardar → Vincular dominio de datos (puede establecerse como origen
   predeterminado de la plataforma).
4. Cada dominio puede vincularse a un origen de consulta independiente; los dominios no
   vinculados recurren al origen de la plataforma con `is_default=1`.

## 3. Modelo de lenguaje

Panel de administración → «Seguridad y auditoría → Modelo de lenguaje»:

- Puede registrar varios, pero solo uno está activo globalmente.
- Proveedor: `openai` (compatible con OpenAI) o `anthropic` (Messages).
- La clave solo se guarda como nombre de variable de entorno; por defecto
  `LLM_<编码>_API_KEY`.
- Antes de activarlo, use «Probar conexión»; si no está activo o falta la clave, se
  producirá un error explícito, sin recurso alternativo silencioso.

## 4. Cuentas e inicio de sesión

### Panel de administración

`sys_admin_user`: nombre de usuario + contraseña (PBKDF2-SHA256). Roles:

| Rol | Capacidades |
|---|---|
| `system_admin` | Control total, incluida la gestión de cuentas de administrador y la exportación de auditoría |
| `business_admin` | Dominios de datos/capa semántica/aprobaciones/permisos/auditoría |
| `data_admin` | Incorporación de datos/cargas/ejecución de propuestas de metadatos |
| `web_user` | **Solo puede iniciar sesión en el portal de consulta**, sin permisos de administración |

Crear una cuenta:

```bash
cd backend
ADMIN_PW='<强口令>' python scripts/create_admin.py \
  --username admin --password-env ADMIN_PW --full-access
```

### Portal web de consulta de datos

El inicio de sesión web reutiliza la cuenta de administrador, pero exige vincular un usuario
de negocio:

- `sys_admin_user.user_id` apunta a un `sys_user` activo; o
- `sys_admin_user.phone` coincide con el `sys_user.phone` de un único usuario activo.

Se emite una cookie HttpOnly con `typ=web` y `aud=web`, que no contiene la identidad de
administrador y no puede llamar a las interfaces de administración. Las cuentas `web_user`
no pueden iniciar sesión en el panel de administración.

## 5. Árbol de organización y permiso a nivel de fila

### Árbol de organización

`sys_org_node` es un árbol de profundidad arbitraria:

- `org_id`: clave principal de negocio del nodo
- `parent_id`: nodo padre
- `level`: profundidad (1..N)
- `node_type`: 1=organización 2=puesto 3=persona
- `hierarchy_path`: ruta materializada

Tras añadir o mover nodos, reconstruya el cierre:

```bash
cd backend
python scripts/rebuild_org_closure.py
```

`sys_org_closure` se usa para expandir «nodo + todos sus subordinados»; con
`include_descendants=0` solo se coincide con el nodo actual.

### Identidad

`sys_user_org_role`:

- `scope_type=all`: completo
- `scope_type=node` + `node_id`: nodo de organización (`include_descendants` controla si
  incluye subordinados)
- `scope_type=self`: uno mismo (por nombre + teléfono)

### Tabla de ámbito a nivel de fila `dim_scope_month`

En el origen de datos de negocio, se usa para asignar «objeto de negocio × año-mes» a
organización/responsable/categoría:

```sql
CREATE TABLE dim_scope_month (
  entity_name   VARCHAR(200) NOT NULL,  -- 业务对象/客户名称
  owner_name    VARCHAR(100) NULL,      -- 负责人姓名
  owner_phone   VARCHAR(32)  NULL,      -- 负责人手机号
  category      VARCHAR(100) NULL,      -- 分类
  org_node_id   VARCHAR(64)  NULL,      -- 对应 sys_org_node.org_id
  year          SMALLINT NOT NULL,
  month         TINYINT NOT NULL
);
CREATE INDEX idx_scope_ym ON dim_scope_month (year, month, org_node_id);
```

Si los nombres de columna de la tabla de negocio son distintos, sobrescríbalos en `.env`:

```ini
PERMISSION_SCOPE_TABLE=dim_scope_month
PERMISSION_SCOPE_COLUMN=entity_name
PERMISSION_SCOPE_RESOLVE_COLUMN=entity_name
PERMISSION_ORG_NODE_COLUMN=org_node_id
PERMISSION_OWNER_NAME_COLUMN=owner_name
PERMISSION_OWNER_PHONE_COLUMN=owner_phone
PERMISSION_CATEGORY_COLUMN=category
```

Si no usa el permiso a nivel de fila, establezca la dimensión de identidad como no
restrictiva (`governed=0`) o configure solo permisos de dominio de datos.

## 6. Publicidad y derechos de autor

La publicidad del pie de página proviene por defecto de `https://www.wakeon.cn/ads.json`.
El backend `/api/public/sponsor` la obtiene, valida, almacena en caché y aplica un respaldo;
el navegador no accede directamente al dominio externo, lo que evita problemas de
CORS/CSP/contenido mixto.

```ini
SPONSOR_ENABLED=true
SPONSOR_ADS_URL=https://www.wakeon.cn/ads.json
SPONSOR_CACHE_SECONDS=600
SPONSOR_TIMEOUT_SECONDS=3
COMMERCIAL_URL=https://www.wakeon.cn/
COPYRIGHT_HOLDER=观象问数
REPO_URL=https://github.com/wakeoncn/guanxiang
```

Para desactivar la publicidad: `SPONSOR_ENABLED=false` (la línea de copyright se sigue
mostrando). Consulte el contrato en [sponsor-api.es.md](sponsor-api.es.md).

## 7. Configuración de producción

```ini
APP_ENV=production
SESSION_SECRET=<强随机>
COOKIE_SECURE=true
WEB_BASE_URL=https://your.domain
CORS_ORIGINS=https://your.domain
```

Antes de publicar:

```bash
cd backend
python scripts/preflight.py --production
```

Un código de salida 1 indica elementos bloqueantes; no pase a producción. Recomendaciones
para producción:

- Termine TLS en el proxy inverso; use https en `WEB_BASE_URL`.
- Monte el artefacto compilado del panel de administración en `/console/` y el del portal
  de consulta en `/data/`.
- Haga copias de seguridad periódicas de la base de datos del sistema; respalde
  `GUANXIANG_SECRET_KEY` por separado.
- Use cuentas de solo lectura para los orígenes de datos; para las cargas que escriben en
  la base de datos, use una cuenta independiente con privilegios mínimos.
