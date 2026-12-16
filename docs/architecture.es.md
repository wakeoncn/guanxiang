# Arquitectura

> [中文](architecture.md) · [English](architecture.en.md) · [日本語](architecture.ja.md) · [Español](architecture.es.md) · [Français](architecture.fr.md) · [Deutsch](architecture.de.md)

## Componentes

| Directorio | Responsabilidad |
|---|---|
| `backend/` | FastAPI: interfaz de análisis (para skills), interfaz de administración, interfaz web de consulta de datos; inyección de permisos, auditoría, memoria de negocio |
| `admin/` | Consola de administración React: dominios de datos/capa semántica, incorporación de datos, cargas y aprobación de propuestas, permisos, cuentas, claves, modelos de lenguaje, memoria, auditoría |
| `web/` | Portal React de consulta de datos: selección de dominio de datos, preguntas, progreso en tiempo real, gráficos, informes, consulta rápida, memoria de negocio |
| `skills/db-analysis/` | Skill de análisis de solo lectura: `dq.py` llama a 4 endpoints congelados |

## Cadena de solicitudes

```text
浏览器 / AI 技能
   │
   ├─ 管理端 Bearer JWT ──► /api/admin/*
   ├─ Web Cookie JWT ─────► /api/web/*
   └─ X-Api-Key ──────────► /api/analysis/*
                              │
                    ┌─────────▼──────────┐
                    │ 身份与数据域权限    │
                    │ 表/列白名单        │
                    │ SQL AST 校验       │
                    │ 行级权限注入       │
                    │ 只读执行 + 审计    │
                    └─────────┬──────────┘
                              │
                    业务查询源（只读）
```

## Cuatro capas de defensa

1. **Identidad**: tres entradas —panel de administración, portal de consulta y skills—; la
   clave de la skill solo se vincula a usuarios de negocio y nunca lleva identidad de
   administrador.
2. **Lista blanca**: el SQL solo puede referenciar tablas y columnas registradas en el
   dominio actual; lo no registrado se rechaza.
3. **Validación de SQL**: un único SELECT/WITH; se prohíben operaciones de escritura, la
   base de datos del sistema, referencias entre bases y funciones peligrosas; si el análisis
   sintáctico falla, se rechaza.
4. **Inyección de permisos**: el servidor añade obligatoriamente las restricciones a nivel
   de fila al SQL final; sin identidad → `WHERE 1=0`; solo restringe, nunca amplía.

## Enrutamiento de orígenes de datos

- La obtención de datos solo se conecta a las filas registradas en `sys_datasource`.
- Un dominio puede vincularse a un origen de consulta independiente; los dominios no
  vinculados recurren al origen de la plataforma con `is_default=1`.
- La resolución se concentra en `app/datasource/routing.py`; el nombre de la base y el
  dialecto se guardan en `contextvars`, de modo que las solicitudes concurrentes no se
  afectan entre sí.
- Controladores: MySQL/MariaDB, PostgreSQL, Oracle, SQL Server, SQLite (archivo de solo
  lectura).

## Modelo de identidad

- Panel de administración: `sys_admin_user`, nombre de usuario + contraseña → Bearer JWT
  (`typ=admin`).
- Portal web: la misma cuenta + un usuario de negocio vinculado → JWT en cookie HttpOnly
  (`typ=web`, `aud=web`). El rol `web_user` solo puede iniciar sesión en el portal web.
- Skills: el administrador emite una API Key (SHA-256 en la base de datos; el texto plano
  solo se devuelve una vez al emitirla).
- Identidad a nivel de fila: nodo del árbol de organización / uno mismo / completo; el nodo
  puede incluir todos sus subordinados; también se puede autorizar por categoría.

## IA e informes

- El modelo de lenguaje solo reconoce la fila con `is_default=1` en `sys_llm_config`; la
  clave solo se guarda como nombre de variable de entorno.
- Los metadatos de IA y los resultados de reconocimiento de cargas son propuestas; solo se
  escriben en la capa semántica tras la aprobación del administrador.
- Los fragmentos del informe se reconstruyen según una lista de permitidos, con nonce de CSP
  y un iframe `sandbox="allow-scripts"` en el frontend; las cifras y los gráficos solo se
  derivan de las filas del resultado de la consulta.

## Memoria de negocio

Preguntas/correcciones → tabla de observaciones → destilación periódica en memoria de usuario
→ síntesis en memoria global cuando varios usuarios del mismo dominio la respaldan. La
memoria solo entra en los prompts; no se escribe en la capa semántica, no participa en la
lista blanca de tablas, no se inyecta en los permisos ni se compone en SQL.
