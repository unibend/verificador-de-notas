# Verificador de Notas UNETI (v4.1.3)

¡Mantente al tanto de tus calificaciones, próximas entregas y canales de comunicación de la UNETI con notificaciones automáticas!

## Descripción

**Verificador de Notas UNETI** es una aplicación de escritorio (Windows y Linux) conectada directamente a la API oficial de Moodle del Campus Virtual UNETI. Sincroniza tus cursos, calificaciones, entregas pendientes y enlaces de grupos de forma local y segura en SQLite, comparando cambios automáticamente para alertarte al instante.

## Características principales

- **Panel de Inicio (Dashboard)**: Vista por **Tarjetas** o **Lista** ordenable con resumen por materia, calificación acumulada, conteo de actividades pendientes/completadas y acceso directo al grupo/canal configurado en cada curso (Telegram, WhatsApp, Discord, Meet, Zoom, etc.).
- **Entregas y Eventos**: Monitorea tareas, cuestionarios, glosarios, foros, talleres, lecciones y eventos del calendario ordenados por urgencia, con columnas redimensionables, reordenables y ordenables. Opción en **Configuración → Sincronización** para ocultar tareas ya entregadas sin silenciar sus avisos de cambios.
- **Calificaciones e Historial de Actividad**: Desglose por materia con búsqueda rápida, exportación CSV y cambio de tema claro/oscuro en **Configuración → Avanzado**, persistencia automática del tamaño/posición de ventana, divisores y ancho/orden de columnas, y registro persistente de cambios.
- **Instancia Única y Líder Activo**: Evita instancias duplicadas enfocando y alertando la ventana abierta; si se inicia otra con `--allow-multi`, la última utilizada asume el liderazgo para consultas API y escritura.
- **Alertas Sonoras y de Escritorio**: Notificaciones nativas en Linux y Windows acompañadas de notificaciones internas (toast) y un sintetizador de timbre integrado con melodías predefinidas o importación personalizada (`.wav`, `.ogg`, `.mp3`, `.flac`, `.mid`/`.midi`, `.json`).
- **Almacenamiento Seguro**: Las credenciales y el token de Moodle se resguardan mediante el gestor seguro del sistema operativo (`keyring`) y el registro redacta automáticamente tokens y contraseñas.
- **Modo Desarrollador y Simulador Mock**: Base de datos aislada y cliente Mock integrado para probar cambios y respuestas JSON sin afectar tu cuenta real.

## Instalación y Ejecución

### Opción 1: Ejecutables precompilados (Releases)

1. Descarga directamente desde la [página oficial de descargas](https://unibend.github.io/verificador-de-notas/) o desde la sección de [Releases](https://github.com/unibend/verificador-de-notas/releases) en GitHub.
2. Elige el paquete para tu sistema operativo:
   - **Windows**: `VerificadorNotas.exe`
   - **Linux**: binario standalone `VerificadorNotas` o paquete portable `VerificadorNotas-x86_64.AppImage` (`chmod +x` antes de ejecutar).

### Opción 2: Ejecutar desde el código fuente (con entorno virtual automático)

Requiere **Python 3.10+** instalado en el sistema:

- **Linux / macOS**:
  ```bash
  chmod +x run.sh
  ./run.sh
  ```
- **Windows**:
  Haz doble clic en `run.bat` o ejecuta desde CMD/PowerShell:
  ```bat
  run.bat
  ```

Ambos scripts crean automáticamente la carpeta `venv` si no existe, la activan, instalan las dependencias de `requirements.txt`, ejecutan las auto-pruebas unitarias e inician la aplicación.

También puedes pasar parámetros opcionales (`--mock`, `--dev`, `--allow-multi`, `--test-only`, `--skip-tests`), por ejemplo:
```bash
./run.sh --mock --dev
```

## Uso Diario

1. Al abrir la aplicación por primera vez, inicia sesión en **Configuración → Cuenta** (o presiona **Probar con Datos Mock**).
2. Usa **Verificar Ahora** en la barra superior para sincronizar manualmente en paralelo, o activa el monitoreo periódico en **Configuración → Sincronización**.
3. Al cerrar la ventana principal, la aplicación permanece activa en la bandeja del sistema para seguir vigilando tus notas y entregas.

## Seguridad y Privacidad

- **Credenciales protegidas**: Tus contraseñas nunca se almacenan en texto plano; el token de Moodle se guarda en Windows Credential Manager o Linux Secret Service (`keyring`).
- **Conexión directa**: La aplicación se comunica únicamente con `https://www.uneti.edu.ve/campus` sin servidores intermedios.

## Soporte

Si encuentras algún problema o tienes sugerencias, abre un ticket en la sección de [Issues](https://github.com/unibend/verificador-de-notas/issues).

---

**Nota**: Esta herramienta es un proyecto independiente desarrollado para estudiantes y no está afiliada oficialmente con la UNETI. Úsalo bajo tu propia responsabilidad.
