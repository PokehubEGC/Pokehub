<div align="center">

  <!-- Workflows de CI -->
  <a href="https://github.com/PokehubEGC/Pokehub/actions/workflows/CI_pytest.yml">
    <img src="https://github.com/PokehubEGC/Pokehub/actions/workflows/CI_pytest.yml/badge.svg?branch=main" alt="Batería de pruebas de Pytest">
  </a>
  <a href="https://github.com/PokehubEGC/Pokehub/actions/workflows/CI_lint.yml">
    <img src="https://github.com/PokehubEGC/Pokehub/actions/workflows/CI_lint.yml/badge.svg?branch=main" alt="Análisis estático del código">
  </a>
  <a href="https://github.com/PokehubEGC/Pokehub/actions/workflows/CI_commits.yml">
    <img src="https://github.com/PokehubEGC/Pokehub/actions/workflows/CI_commits.yml/badge.svg?branch=main" alt="Verificador de la sintaxis de los commits">
  </a>

  <!-- Codacy -->
  <a href="https://app.codacy.com/gh/PokehubEGC/Pokehub/dashboard">
    <img src="https://app.codacy.com/project/badge/Grade/d760ddcf67744a53bb929ec6c4c52b33" alt="Calidad del código en Codacy">
  </a>
  <a href="https://app.codacy.com/gh/PokehubEGC/Pokehub/dashboard">
    <img src="https://app.codacy.com/project/badge/Coverage/d760ddcf67744a53bb929ec6c4c52b33" alt="Cobertura del código en Codacy">
  </a>

</div>

<p align="center">
  <img src="app/static/media/logos/pokehub_logo.png" alt="Logotipo de Pokéhub" width="400">
</p>

# Pokéhub

**Pokéhub** es una plataforma web de código abierto para almacenar,
gestionar, explorar y compartir conjuntos de datos de equipos Pokémon
en formato **JSON** y modelos de características en formato **UVL**
(Universal Variability Language, lenguaje universal de variabilidad).

Desarrollado a partir de [UVLHub](https://github.com/diverso-lab/uvlhub),
Pokéhub amplía su funcionalidad original con soporte específico para
los equipos Pokémon, que incluye la validación de la estructura de los
archivos JSON, la gestión de conjuntos de datos y la visualización de
equipos, manteniendo sus capacidades de modelado de características.

La plataforma se integra con **Zenodo** para la publicación de conjuntos
de datos y la asignación de DOI, con **GitHub** para la integración con
repositorios y con **FlamaPy** para el análisis de modelos de
características. También permite la búsqueda de conjuntos de datos,
el control de versiones, las valoraciones de la comunidad y la generación
de modelos de características.

Pokéhub está desarrollado sobre
[`splent_framework`](https://pypi.org/project/splent-framework/) como una
aplicación modular de Flask, organizada en módulos funcionales autónomos
bajo `app/`, e incluye **rosemary**, la interfaz de línea de comandos
(CLI) del proyecto.

---

## Inicio rápido

Tres pasos para poner en marcha el entorno de desarrollo completo con Docker:

```bash
# 1. Clonar el repositorio
git clone <repo-url> uvlhub
cd uvlhub

# 2. Crear el archivo de entorno a partir de la plantilla
cp .env.docker.example .env

# 3. Construir las imágenes e iniciar los servicios
docker compose -f docker/docker-compose.dev.yml up -d --build
```

Una vez iniciados los contenedores, accede a:

```
http://localhost
```

(nginx escucha en el puerto `:80` y actúa como proxy hacia `web:5000`.)

> La primera compilación tarda un tiempo (se compilan paquetes wheel pesados como `python-sat`, `dd` y `gevent`); gracias al montaje de la caché de pip mediante BuildKit, las compilaciones posteriores son rápidas.

---

## Tecnologías

| Capa | Tecnología |
|------|------------|
| Web | **Flask 3.1** |
| ORM | **SQLAlchemy 2.0** + Flask-Migrate |
| Base de datos | **MariaDB** |
| Colas y sesiones | **Redis** + **RQ** |
| Búsqueda | **Elasticsearch** |
| Frontend | **Webpack** (recursos específicos de cada módulo funcional) |
| Infraestructura común | **splent_framework** |

Otros servicios del entorno de desarrollo: **MailHog** (interfaz de usuario `:8025`, SMTP `:1025`) y una **Selenium Grid** (hub `:4444` + Chrome + Firefox) para las pruebas de extremo a extremo (E2E).

Requisito principal: **Python 3.13**. Las versiones de todas las dependencias están fijadas en `pyproject.toml` (`[project.dependencies]`) y estas se instalan mediante `pip install .`. La CLI **rosemary** es un paquete independiente que se instala mediante `pip install -e ./rosemary`.

---

## Documentación

Toda la documentación del proyecto se encuentra en [`docs/`](docs/):

| Documento | Contenido |
|-----------|-----------|
| [getting-started.md](docs/getting-started.md) | Configuración del entorno y primeros pasos. |
| [architecture.md](docs/architecture.md) | Arquitectura del producto basada en `splent_framework`: `create_app`, configuración y carga de módulos funcionales. |
| [features.md](docs/features.md) | Estructura de un módulo funcional y catálogo de los módulos incluidos. |
| [rosemary.md](docs/rosemary.md) | Referencia de la CLI `rosemary` y sus comandos. |
| [testing.md](docs/testing.md) | Pirámide de pruebas de splent y procedimiento para ejecutar los tests. |
| [deployment.md](docs/deployment.md) | Despliegue en producción con Docker y CD. |
