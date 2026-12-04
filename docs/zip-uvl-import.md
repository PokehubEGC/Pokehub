# Importación ZIP y validación UVL

## Procesar un ZIP

`app.features.hubfile.zip_processor.open_zip(source, *, extensions, folder=None, strip_wrapper=False, limits=ZipLimits(), budget=None)` acepta una ruta o un flujo binario posicionable, como `BytesIO`. El llamador conserva la propiedad del flujo. El conjunto de extensiones corresponde al formato del dataset. Se admiten con o sin punto e independientemente de las mayúsculas.

`ZipLimits` permite cambiar `compressed_bytes` (20 MiB), `expanded_bytes` (100 MiB) y `entries` (1.000). El recuento real del directorio central se comprueba antes de cargar el inventario completo. Para un lote, crea un `ZipBudget(remaining_bytes=100 * 1024 * 1024)` y pásalo secuencialmente a cada llamada del mismo lote. Se reserva el tamaño declarado, incluidos los formatos omitidos, después de comprobar el inventario. Un fallo previo a la reserva deja el presupuesto intacto. Un fallo posterior conserva el cargo completo. `batch_size_limit` indica que el consumidor debe detener el lote.

`strip_wrapper=True` elimina una primera carpeta común a todos los archivos de las extensiones seleccionadas, siempre que ninguno esté en raíz. `folder` se interpreta tras ese paso y se convierte en la raíz de las rutas devueltas. Por ejemplo, con un árbol `repo/modelos/ejemplo.UVL`, usa `strip_wrapper=True, folder="modelos"` para obtener `ejemplo.UVL`. El filtro compara componentes completos y distingue mayúsculas en las carpetas.

`ZipContents.candidates` contiene las rutas originales POSIX, las relativas a la selección y las rutas temporales en disco. `ZipContents.omitted` contiene las rutas no seleccionadas y los códigos `extension_not_selected` u `outside_selected_folder`. Una selección vacía produce cero candidatos. Las carpetas vacías no se materializan. Los ZIP anidados se tratan como archivos ordinarios y quedan omitidos si su extensión está fuera de la selección.

`ZipImportError.code` identifica un error del ZIP completo. Incluye problemas de rutas, colisiones, entradas especiales, cifrado, compresión incompatible, integridad, cuotas y E/S. Si se produce una excepción antes de devolver los resultados, se descarta todo lo extraído de ese ZIP. Se comprueban las cabeceras locales y los descriptores de datos incluso para entradas omitidas. Para el contenido seleccionado se comprueban el tamaño, el CRC y, en Deflate, el fin real del flujo comprimido. Se admiten ZIP almacenados y Deflate.

## Validar candidatos UVL

`app.features.flamapy.uvl_validator.validate_uvl(path)` devuelve un `UVLValidationResult` con `accepted` y una tupla de `diagnostics`. Cada diagnóstico incluye `code`, `message` y, cuando están disponibles, `line` desde 1 y `column` desde 0. Los códigos distinguen sintaxis, estructura, codificación, lectura, imports, construcciones no soportadas y errores internos. La comprobación usa Flamapy para construir el modelo y admite modelos insatisfacibles. Los imports detectados en el árbol sintáctico se rechazan antes de la construcción.

## Preparar una importación parcial

`process_zip(source, *, extensions, validator, folder=None, strip_wrapper=False, limits=ZipLimits(), budget=None)` usa los parámetros de `open_zip` y llama a `validator(path)` una vez por candidato. El validador recibe un `Path` y devuelve un resultado con `accepted: bool` y `diagnostics`. Cada diagnóstico expone `code` y `message`. El validador puede agregar campos como la línea y la columna. Los archivos inválidos se expresan mediante el resultado del validador. Una excepción del validador interrumpe la operación y libera el temporal.

El resultado agrupa `accepted` (candidatos con ruta original, relativa y temporal), `rejected` (rutas original y relativa junto con sus diagnósticos) y `omitted` (ruta original y código de omisión). Si falla el ZIP se propaga `ZipImportError` y no se devuelve un resultado parcial. Un ZIP bien formado puede producir cero aceptados con diagnósticos para cada modelo rechazado.

```python
from shutil import copyfileobj

from app.features.flamapy.uvl_validator import validate_uvl
from app.features.hubfile.zip_processor import ZipBudget, ZipImportError, process_zip

def prepare_for_confirmation(upload, zip_staging, budget: ZipBudget):
    # Directorio privado y nuevo para este ZIP, gestionado por el servicio común.
    try:
        with process_zip(
            upload, extensions={".uvl"}, validator=validate_uvl,
            strip_wrapper=True, budget=budget,
        ) as result:
            for candidate in result.accepted:
                target = zip_staging.joinpath(*candidate.relative_path.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with candidate.local_path.open("rb") as source, target.open("xb") as destination:
                    copyfileobj(source, destination)
            return {
                "accepted": [f.relative_path.as_posix() for f in result.accepted],
                "rejected": [
                    {
                        "path": f.original_path.as_posix(),
                        "diagnostics": [
                            {"code": d.code, "message": d.message,
                             "line": getattr(d, "line", None), "column": getattr(d, "column", None)}
                            for d in f.diagnostics
                        ],
                    }
                    for f in result.rejected
                ],
                "omitted": [
                    {"path": f.original_path.as_posix(), "code": f.code}
                    for f in result.omitted
                ],
            }
    except ZipImportError as error:
        return {"archive_error": {"code": error.code, "message": str(error)}}
```

Las rutas `local_path` caducan al salir del `with`, también si el consumidor lanza una excepción. Para persistir tras una confirmación, conserva en un espacio propio solo los candidatos aceptados y su ruta relativa. Cuando se recorra un árbol para persistir, debe ser ese árbol de aceptados. La raíz interna del extractor puede contener candidatos rechazados y se elimina al cerrar el contexto.

El ejemplo prepara un ZIP en un directorio propio y crea cada destino en modo exclusivo (`xb`). Varios ZIP o adjuntos pueden producir la misma ruta relativa. Antes de copiar a un staging compartido, el servicio común debe resolver las colisiones y deduplicar los destinos de **todo el lote**. Debe mantener la creación exclusiva al copiar para que un destino existente produzca un error. Si falla la copia al staging propio, el servicio común se ocupa de descartar sus copias parciales.

El servicio común acumula los aceptados, rechazados y omitidos de los ZIP y adjuntos. Incorpora cada `archive_error` al resumen como error global del ZIP correspondiente, en una lista separada de los rechazos individuales. Una vez procesado el lote y resueltos sus destinos, solicita confirmación si el resultado acumulado contiene aceptados y rechazados, aunque procedan de ZIP distintos. Si no quedan aceptados, devuelve el resumen sin crear el dataset. Los omitidos por sí solos no requieren confirmación.

Para un ZIP de GitHub, Lorenzo puede usar `process_zip(download, extensions={".uvl"}, validator=validate_uvl, folder="modelos", strip_wrapper=True, budget=budget)`. Cuando disponga de su validador JSON, puede usar `process_zip(download, extensions={".json"}, validator=validate_json, folder="equipos", strip_wrapper=True, budget=budget)`. La descarga debe ser posicionable. Si se recibe por streaming, se puede copiar primero a un temporal con límite de tamaño. Para extraer candidatos sin clasificarlos sigue disponible `open_zip`. Las funciones se importan desde el entorno instalado de PokéHub y se usan sin contexto Flask ni conexión a la base de datos.

## Integración pendiente

`UploadIngestService.prepare_uvls` conserva la firma y usa `process_zip`. Normaliza el sufijo a `.uvl` para el recorrido de persistencia y compara destinos de forma portable al combinar ZIP y adjuntos. Deduplica por destino normalizado y contenido. Para nombres en conflicto con contenido distinto, conserva ambos con un sufijo de hash y, de ser necesario, un contador. Rechaza los conflictos entre archivos y directorios. Los prefijos UUID se quitan de los adjuntos individuales. A diferencia del flujo anterior, los miembros ZIP conservan sus prefijos UUID originales.

Solo el adaptador provisional falla y elimina todo su staging si hubo un modelo rechazado. El llamador antiguo persistiría automáticamente un resultado parcial. Irene debe sustituir ese tramo por `process_zip` y usar los resultados antes de crear el dataset. El consumidor se ocupa de limpiar cualquier staging que reciba o cree.

Queda pendiente con Irene:

- Generar el nombre de almacenamiento inicial en el servidor y confinar la escritura de `/hubfile/upload` al temporal autorizado.
- Comprobar la pertenencia de las rutas de los adjuntos individuales al temporal antes de abrirlas.
- Preparar y validar antes de crear el dataset. El flujo actual confirma la creación antes de llamar al staging.
- Gestionar la confirmación de importaciones parciales, la limpieza y la caducidad de su staging.
- Alinear Dropzone con los 20 MiB por petición de Flask. Un envío multipart deja algo menos de espacio disponible para el ZIP.
