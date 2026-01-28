#  Verificador de Notas UNETI

¡Mantente al tanto de tus calificaciones de la UNETI con notificaciones automáticas!

##  Descripción

Este proyecto es una herramienta útil para los estudiantes de la UNETI que desean monitorear sus calificaciones. El programa funciona de manera muy sencilla: **se conecta al servidor de la universidad, extrae tus calificaciones más recientes y las guarda de forma segura en tu computadora**. De esta manera, puede comparar los datos y notificarte inmediatamente cuando haya algún cambio en tus notas.

##  Características principales

- **Monitoreo Automático**: Revisa tu cuenta periódicamente sin que tengas que entrar a la página.
- **Notificaciones Instantáneas**: Recibe alertas en tu escritorio (Windows o Linux) cuando una nota cambie o se publique una nueva.
- **Almacenamiento Seguro**: Tus credenciales se guardan protegidas usando el sistema de seguridad nativo de tu sistema operativo (Keyring).
- **Ejecución Silenciosa**: El programa funciona discretamente en segundo plano, minimizado en la barra de tareas.
- **Historial Offline**: Tus notas se guardan localmente en una base de datos, por lo que puedes consultarlas incluso sin internet.

##  Instalación y Configuración

###  Descarga:

1. Ve a la página de [Releases](https://github.com/unibend/verificador-de-notas/releases) y descarga el ejecutable para tu sistema operativo (Windows o Linux).
2. Ejecuta el archivo descargado para iniciar el programa.

 **Inicio Automático**: Si deseas que el programa se inicie con tu computadora, puedes crear un acceso directo a la aplicación y colocarlo en tu carpeta de inicio (En Windows: `shell:startup`).

###  Configuración:

Al abrir la aplicación por primera vez, haz clic en el botón de **Configuración**. Ingresa tus credenciales de la UNETI y establece con qué frecuencia deseas que el programa revise tus calificaciones.

##  Seguridad y Privacidad

Nos tomamos tu privacidad muy en serio:

- **Cifrado de Credenciales**: No guardamos tu contraseña en archivos de texto. Utilizamos el gestor de credenciales seguro de tu sistema operativo (Windows Credential Manager en Windows, o Keyring en Linux).
- **Conexión Directa**: La aplicación se conecta directamente a los servidores de la UNETI; no hay intermediarios ni servidores de terceros.
- **Respeto al Servidor**: El sistema está diseñado para realizar consultas de forma responsable, evitando sobrecargar los servicios de la universidad.

##  Uso Diario

###  Verificación Manual:

Aunque el programa revisa automáticamente, siempre puedes forzar una revisión haciendo clic en el botón **"Verificar Notas"**. Espera a que termine el proceso y verás los resultados actualizados en la pantalla.

### Notificaciones:

Recibirás avisos cuando:
-  Se publique una nueva calificación.
-  Un profesor actualice una nota existente.
-  Se detecte una nueva materia en tu perfil.

##  Soporte

Si tienes algún problema o sugerencia:

- **Issues en GitHub**: Utiliza la sección de [Issues](https://github.com/unibend/verificador-de-notas/issues).


---

**Nota**: Esta herramienta es un proyecto independiente desarrollado para estudiantes y no está afiliada oficialmente con la UNETI. Úsalo bajo tu propia responsabilidad.
