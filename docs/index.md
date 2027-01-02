# MiGo Integration Documentation

Welcome to the MiGo (Netatmo) integration documentation for Home Assistant.

## Quick Links

- [Installation Guide](installation.md) - How to install and configure the integration
- [Configuration](configuration.md) - Available options and settings
- [Entities Reference](entities.md) - List of all entities and their attributes
- [Troubleshooting](troubleshooting.md) - Common issues and solutions
- [API Reference](api/reference.md) - Technical API documentation

## Development

- [Contributing](../CONTRIBUTING.md) - How to contribute to the project
- [Architecture](development/architecture.md) - Code structure and design patterns
- [Testing](development/testing.md) - How to run and write tests
- [Publishing](development/publishing.md) - Submitting to the HACS default store

## Overview

This integration connects your Saunier Duval thermostat (controlled via the MiGO app) to Home Assistant using the Netatmo API.

### Requirements

- Home Assistant 2026.9.2 or later (the floor declared in `hacs.json`)
- A Saunier Duval thermostat compatible with the **MiGO** app
- Valid MiGO app credentials (email and password)

### Supported Devices

Saunier Duval thermostats that use the MiGO app (not MiGO Link). The README lists
the [tested boilers](../README.md#tested-boilers).
