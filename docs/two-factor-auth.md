# Autenticación en dos pasos (2FA con TOTP)

Los usuarios pueden proteger su cuenta con un segundo factor TOTP (RFC 6238), compatible con Google Authenticator, Aegis, FreeOTP y cualquier otra aplicación de autenticación estándar. Se genera con `pyotp` y el código QR con `qrcode`, como SVG embebido.

## Activación

Desde **Edit profile** (`/profile/edit`), la tarjeta *Two-factor authentication* enlaza con `/profile/2fa/setup`. Esa página genera un secreto, muestra el QR (`otpauth://totp/Pokehub:<email>?secret=...&issuer=Pokehub`) y la clave para introducirla a mano. Mientras no se confirma, el secreto solo vive en la sesión (`two_factor_setup_secret`) y se mantiene entre recargas. Al enviar un primer código válido se guarda en `user.otp_secret` y se activa `user.otp_enabled`. Un código incorrecto devuelve 400 y deja el 2FA desactivado.

El emisor que muestran las aplicaciones se configura con `TOTP_ISSUER` en la configuración de Flask; por defecto es `Pokehub`.

## Inicio de sesión

Si la contraseña es correcta y el usuario tiene el 2FA activo, `/login` **no** inicia sesión: guarda un login pendiente en la sesión (`two_factor_pending_login`) y redirige a `/login/2fa`. Solo tras un código válido se llama a `login_user` y se respeta el `next` original, si es seguro.

- El login pendiente caduca a los 5 minutos (`PENDING_2FA_TTL_SECONDS`).
- Tras 5 códigos incorrectos (`PENDING_2FA_MAX_ATTEMPTS`) se descarta y hay que volver a introducir la contraseña.
- Se acepta un paso de 30 s de desfase de reloj en cada sentido.
- Cada código es de un solo uso: se guarda el último paso aceptado (`otp_last_used_step`) y se rechazan ese y los anteriores.

`AuthenticationService.login()` nunca inicia sesión a un usuario con 2FA; para el flujo con contraseña usa `authenticate()` más `start_two_factor_login()` / `complete_two_factor_login()`.

## Desactivación

La tarjeta del perfil muestra, con el 2FA activo, un formulario que hace `POST /profile/2fa/disable` con un código actual válido. Si es correcto se borran el secreto y el estado; si no, el 2FA sigue activo.

## Alcance

El segundo factor se exige en el inicio de sesión con email y contraseña. Los accesos mediante GitHub u ORCID y el enlace de confirmación de email siguen su propio flujo y no lo solicitan.

## Base de datos

La migración `c3d4e5f6a7b8` añade a `user` las columnas `otp_secret`, `otp_enabled` y `otp_last_used_step`.
