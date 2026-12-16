# Preguntas frecuentes

> [中文](faq.md) · [English](faq.en.md) · [日本語](faq.ja.md) · [Español](faq.es.md) · [Français](faq.fr.md) · [Deutsch](faq.de.md)

### ¿Por qué el repositorio open source no incluye la base de datos de demostración?

La base de datos de demostración de los 8 grandes dominios de datos de negocio es un activo
de demostración comercial y no se distribuye con la edición de código abierto. El
repositorio solo conserva capturas y descripciones de los métodos de análisis (consulte
[demo-showcase.es.md](demo-showcase.es.md)). La edición de código abierto se inicia con una
base de datos del sistema vacía; basta con conectar su propia base de datos.

### ¿Por qué el portal web de consulta de datos usa cuentas de administrador para iniciar sesión?

La edición de código abierto no incluye SSO de terceros y reutiliza el sistema de nombre de
usuario + contraseña de `sys_admin_user`. La cuenta debe estar vinculada a un usuario de
negocio (`sys_admin_user.user_id` o coincidencia de teléfono con `sys_user`); de lo
contrario, solo podrá iniciar sesión en el panel de administración y no podrá consultar
datos. El rol `web_user` solo puede iniciar sesión en el portal de consulta y no puede entrar
en la consola.

### ¿Cómo se crea un usuario de consulta de datos?

```bash
cd backend
U_PW='<口令>' python scripts/create_admin.py \
  --username analyst --password-env U_PW --role web_user --full-access
```

`--full-access` crea o reutiliza el usuario de negocio y lo vincula al mismo tiempo. Los
permisos más detallados se ajustan en «Reglas de permisos» del panel de administración.

### ¿Qué bases de datos son compatibles?

Orígenes de consulta: MySQL/MariaDB, PostgreSQL, Oracle, SQL Server, SQLite (archivo de solo
lectura). Cargas que escriben en la base de datos: MySQL/PostgreSQL/Oracle/SQL Server; SQLite
no admite cargas. Base de datos del sistema: SQLite (predeterminada), MySQL, PostgreSQL.

### ¿Qué modelos de lenguaje son compatibles?

Endpoints compatibles con OpenAI y Anthropic Messages. Se registran en «Seguridad y
auditoría → Modelo de lenguaje» del panel de administración; la clave solo se guarda como
nombre de variable de entorno. Si no hay ninguno activo, el análisis y el reconocimiento no
están disponibles.

### ¿Cómo se desactiva la publicidad del pie de página?

Establezca `SPONSOR_ENABLED=false` en `.env` y reinicie el backend. La línea de copyright se
sigue mostrando; el contrato del contenido publicitario se describe en
[sponsor-api.es.md](sponsor-api.es.md).

### ¿Por qué el pie de página muestra wakeon.cn?

La edición de código abierto es la puerta de entrada comercial: la publicidad del pie de
página y los enlaces de copyright apuntan a la demostración comercial y a los servicios de
implementación. Puede desactivar la publicidad, pero conserve la licencia AGPL y el aviso de
copyright.

### ¿Es obligatorio configurar el permiso a nivel de fila?

No. Puede usar solo permisos de dominio de datos; el permiso a nivel de fila (árbol de
organización/uno mismo/categoría) se activa según necesidad. Si lo necesita, prepare la tabla
`dim_scope_month` y configúrelo en «Reglas de permisos»; consulte
[configuration.es.md](configuration.es.md).

### ¿Cómo se puede contribuir?

Consulte [CONTRIBUTING.md](../CONTRIBUTING.md). Para problemas de seguridad, use un canal
privado; consulte [SECURITY.md](../SECURITY.md).
