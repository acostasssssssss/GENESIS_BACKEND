Paso a paso en Google Cloud Console ($0, ~5 minutos)
(Los nombres exactos de algunos botones pueden variar ligeramente según el idioma o versión actual de Google Cloud).

Entra a Google Cloud: Abre [https://console.cloud.google.com/](https://console.cloud.google.com/) con tu cuenta de Gmail y selecciona tu proyecto Genesis arriba a la izquierda (el mismo que ya te aparecía en AI Studio, o crea uno nuevo si prefieres).

Habilita la API de Gmail:

En el menú lateral ve a APIs y servicios > Biblioteca.

Busca Gmail API, entra y haz clic en Habilitar.

Configura la pantalla de consentimiento (Google Auth Platform):

En el menú lateral ve a APIs y servicios > Pantalla de consentimiento de OAuth (en la interfaz nueva aparece como Google Auth Platform > Descripción general / Público).

Elige tipo de usuario Externo (External).

Nombre de la app: GENESIS, y pon tu correo en correo de asistencia y contacto del desarrollador.

Paso clave — Usuarios de prueba (Test users): En la sección Público / Audience, agrega tu propia dirección @gmail.com como usuario de prueba. Esto te permite usar la API gratis en modo Pruebas sin tener que pasar por la verificación pública de Google.

Crea y descarga la credencial de Escritorio:

Ve a Credenciales (o Clientes) > + Crear credenciales > ID de cliente de OAuth.

Tipo de aplicación: App de escritorio (Desktop app).

Nombre: GENESIS Local.

Haz clic en Crear y luego en Descargar JSON.

Dónde guardar el archivo
Crea una carpeta llamada secrets dentro de GENESIS_BACKEND (GENESIS_BACKEND\secrets\).

Mueve ahí el archivo descargado y renómbralo a gcp-oauth.keys.json (asegúrate de no subir nunca esa carpeta a Git; en el Lote 9.3 la añadiremos a .gitignore).

---------------------------------------------------------------------------

1.Completar el Paso 1 (Correo de asistencia):Haz clic en el menú desplegable Correo electrónico de asistencia al usuario *** y selecciona tu propia dirección de Gmail. Luego pulsa Siguiente.Verification: El asistente colapsa el paso 1 con un check y abre la sección 2. Público.

2.Elegir Externo en el Paso 2 (Público):Selecciona la opción Externo y pulsa Siguiente.Verification: Se abre la sección 3. Información de contacto.

3.Terminar los Pasos 3 y 4 (Contacto y Finalizar):En Información de contacto, escribe tu mismo correo de Gmail y pulsa Siguiente. En 4. Finalizar, marca la casilla de aceptación de políticas y haz clic en Crear.Verification: La consola vuelve a la pantalla principal de Google Auth Platform sin errores.

4.Agregarte como usuario de prueba:En el menú lateral izquierdo, entra a Público, baja hasta Usuarios de prueba, haz clic en + Add users (o Agregar usuarios), escribe tu correo de Gmail y guarda.Verification: Tu dirección de Gmail aparece listada en la tabla de usuarios de prueba.

5.Crear el cliente y descargar el JSON:En el menú lateral izquierdo, entra a Clientes y haz clic en + Crear cliente. En Tipo de aplicación, selecciona App de escritorio, ponle de nombre GENESIS Local y pulsa Crear. En la ventana emergente, haz clic en Descargar JSON.Verification: Se descarga un archivo .json (tipo client_secret_...json) en tu carpeta de Descargas.

![alt text](image-1.png)

para la auenticacion 


. Comando exacto (PowerShell) para autenticar gmail_personal:
    $env:GMAIL_OAUTH_PATH="C:\Users\carlos\Desktop\404-API-PY\GENESIS\GENESIS_BACKEND\secrets\gcp-oauth.ke
    ys.json"
    $env:GMAIL_CREDENTIALS_PATH="C:\Users\carlos\Desktop\404-API-PY\GENESIS\GENESIS_BACKEND\secrets\gmail_
    personal_token.json"
    npx -y @gongrzhe/server-gmail-autoauth-mcp auth
  (Se abrirá el navegador para iniciar sesión con tu cuenta personal y guardará el token exclusivamente en
  secrets\gmail_personal_token.json.)
  3. Para agregar luego una segunda o tercera cuenta (gmail_secundario / gmail_trabajo):
      • Repite el mismo comando cambiando solo GMAIL_CREDENTIALS_PATH al archivo de token de esa cuenta:
        $env:GMAIL_OAUTH_PATH="C:\Users\carlos\Desktop\404-API-PY\GENESIS\GENESIS_BACKEND\secrets\gcp-oaut
        h.keys.json"
        $env:GMAIL_CREDENTIALS_PATH="C:\Users\carlos\Desktop\404-API-PY\GENESIS\GENESIS_BACKEND\secrets\gm
        ail_secundario_token.json"
        npx -y @gongrzhe/server-gmail-autoauth-mcp auth

      • Luego cambia "enabled": true en la entrada gmail_secundario (o gmail_trabajo) dentro de
      GENESIS_BACKEND/mcp_servers.json y reinicia el backend.


------------------------------------------------------------------------------------------------------
MCP DE GITHUB PASOS 

Crea tu Fine-Grained Personal Access Token en GitHub:

Ve a GitHub → Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token.

En Repository access, elige All repositories o solo los repositorios que quieras conectar.

En Permissions (Repository permissions), para este Lote 13.1 (Solo Lectura) marca únicamente Read-only en:

Contents

Pull requests

Actions

Issues

Metadata (se marca sola)

Copia el token (github_pat_...) y guárdalo para ponerlo en tu .env.

Descarga el binario de Windows de github-mcp-server:

En [github.com/github/github-mcp-server/releases](https://github.com/github/github-mcp-server/releases), baja el .zip de Windows (Windows_x86_64.zip), extrae github-mcp-server.exe en una carpeta fija (por ejemplo C:\tools\github-mcp-server\github-mcp-server.exe o agrégalo a tu PATH).