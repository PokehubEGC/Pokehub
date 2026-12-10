<div align="center">

  <!-- CI Workflows -->
  <a href="https://github.com/PokehubEGC/Pokehub/actions/workflows/CI_pytest.yml">
    <img src="https://github.com/PokehubEGC/Pokehub/actions/workflows/CI_pytest.yml/badge.svg?branch=main" alt="Pytest Testing Suite">
  </a>
  <a href="https://github.com/PokehubEGC/Pokehub/actions/workflows/CI_lint.yml">
    <img src="https://github.com/PokehubEGC/Pokehub/actions/workflows/CI_lint.yml/badge.svg?branch=main" alt="Python Lint">
  </a>
  <a href="https://github.com/PokehubEGC/Pokehub/actions/workflows/CI_commits.yml">
    <img src="https://github.com/PokehubEGC/Pokehub/actions/workflows/CI_commits.yml/badge.svg?branch=main" alt="Commits Syntax Checker">
  </a>

  <!-- Codacy -->
  <a href="https://app.codacy.com/gh/PokehubEGC/Pokehub/dashboard">
    <img src="https://app.codacy.com/project/badge/Grade/d760ddcf67744a53bb929ec6c4c52b33" alt="Codacy Code Quality">
  </a>
  <a href="https://app.codacy.com/gh/PokehubEGC/Pokehub/dashboard">
    <img src="https://app.codacy.com/project/badge/Coverage/d760ddcf67744a53bb929ec6c4c52b33" alt="Codacy Coverage">
  </a>

</div>

<p align="center">
  <img src="app/static/media/logos/pokehub_logo.png" alt="Pokéhub Logo" width="400">
</p>

# Pokéhub

**Pokéhub** is an open-source web platform for storing, managing,
exploring and sharing Pokémon team datasets in **JSON** format and
feature models in **UVL** (Universal Variability Language) format.

Built upon [UVLHub](https://github.com/diverso-lab/uvlhub), Pokéhub
extends its original functionality with dedicated support for Pokémon
teams, including structured JSON validation, dataset management and
team visualization, while retaining its feature modelling capabilities.

The platform integrates with **Zenodo** for dataset publication and DOI
assignment, **GitHub** for repository integration, and **FlamaPy** for
feature model analysis. It also provides dataset search, versioning,
community ratings and feature model generation.

Pokéhub is built on top of
[`splent_framework`](https://pypi.org/project/splent-framework/) as a
modular Flask application, organized into self-contained features
under `app/`, and ships with **rosemary**, the project's CLI.

---

## Quickstart

Three steps to spin up the full development environment with Docker:

```bash
# 1. Clone the repository
git clone <repo-url> uvlhub
cd uvlhub

# 2. Create the environment file from the template
cp .env.docker.example .env

# 3. Build and start the services
docker compose -f docker/docker-compose.dev.yml up -d --build
```

Once the containers are up, open:

```
http://localhost
```

(nginx listens on port `:80` and proxies to `web:5000`.)

> The first build takes a while (heavy wheels such as `python-sat`, `dd` and `gevent` are compiled); thanks to the BuildKit pip cache mount, subsequent builds are fast.

---

## Stack

| Layer | Technology |
|------|------------|
| Web | **Flask 3.1** |
| ORM | **SQLAlchemy 2.0** + Flask-Migrate |
| Database | **MariaDB** |
| Queues & sessions | **Redis** + **RQ** |
| Search | **Elasticsearch** |
| Frontend | **Webpack** (per-feature assets) |
| Common infrastructure | **splent_framework** |

Other development-environment services: **MailHog** (UI `:8025`, SMTP `:1025`) and a **Selenium Grid** (hub `:4444` + Chrome + Firefox) for end-to-end tests.

Key requirements: **Python 3.13**. All dependencies are pinned in `pyproject.toml` (`[project.dependencies]`) and installed with `pip install .`. The **rosemary** CLI is a separate package installed with `pip install -e ./rosemary`.

---

## Documentation

All project documentation lives in [`docs/`](docs/):

| Document | Contents |
|-----------|-----------|
| [getting-started.md](docs/getting-started.md) | Setting up the environment and first steps. |
| [architecture.md](docs/architecture.md) | Product architecture on `splent_framework`: `create_app`, configuration and feature loading. |
| [features.md](docs/features.md) | Anatomy of a feature and the catalog of included features. |
| [rosemary.md](docs/rosemary.md) | Reference for the `rosemary` CLI and its commands. |
| [testing.md](docs/testing.md) | The splent testing pyramid and how to run the tests. |
| [deployment.md](docs/deployment.md) | Production deployment with Docker and CD. |
