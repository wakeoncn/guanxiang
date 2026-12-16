# Seguridad

> [中文](security.md) · [English](security.en.md) · [日本語](security.ja.md) · [Español](security.es.md) · [Français](security.fr.md) · [Deutsch](security.de.md)

## Claves

- `.env` no se versiona, no se imprime ni se pega en conversaciones; solo se inyecta
  mediante variables de entorno.
- Las contraseñas de los orígenes de datos tienen dos procedencias: la variable de entorno
  `secret_ref` o el texto cifrado AES-256-GCM del panel de administración (clave maestra
  `GUANXIANG_SECRET_KEY`). El texto plano no se guarda en la base de datos, no sale por las
  interfaces ni entra en la auditoría.
- La clave del modelo de lenguaje solo se guarda como nombre de variable de entorno (por
  defecto `LLM_<CODE>_API_KEY`).
- El texto plano de la API Key solo se devuelve una vez al emitirla; en la base de datos
  solo se guarda SHA-256.

## Permisos

- Los permisos solo se inyectan en el servidor; el SQL del llamador nunca es de confianza.
- Sin identidad válida → `WHERE 1=0`; dimensión de control estricto sin reglas → resultado
  vacío (fail-closed).
- Las cuatro capas de defensa —lista blanca de tablas/columnas, validación AST de SQL,
  ejecución de solo lectura y auditoría— son iguales para todos los controladores.
- Los nodos del árbol de organización se expanden por cierre; si el nodo no existe o la
  expansión es demasiado grande, se rechaza, sin abrirse de forma silenciosa.

## Informes

- El informe es contenido no confiable: el servidor lo reconstruye según una lista de
  permitidos y descarta por completo el subárbol de etiquetas peligrosas.
- El contenedor del informe usa una CSP con nonce aleatorio y prohíbe recursos externos,
  scripts en línea y envío de formularios.
- El frontend lo aloja en un iframe con `sandbox="allow-scripts"` (sin `allow-same-origin`).
- Los valores y los datos de los gráficos solo se derivan de las filas del resultado de la
  consulta; el modelo no copia ni calcula cifras.
- La respuesta del informe incluye cabeceras como `Cache-Control: no-store`, `nosniff` y
  `no-referrer`.

## Auditoría y errores

- Las operaciones de escritura de administración se registran en `sys_admin_audit_log`; las
  consultas, en `sys_audit_log`.
- Las respuestas de error incluyen de forma uniforme `detail` en chino, `error_code` y
  `request_id` (`X-Request-Id`).
- Los mensajes de error no muestran los valores de la solicitud, cuentas, hosts, claves ni
  trazas.

## Reporte de vulnerabilidades

Consulte [SECURITY.md](../SECURITY.md). No divulgue detalles de vulnerabilidades ni claves
en Issues públicos.
