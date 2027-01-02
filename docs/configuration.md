# Configuration

This page describes all available configuration options for the MiGo integration.

## Initial Setup

The integration is configured through the UI. During setup, you'll need:

| Field | Description |
|-------|-------------|
| Email | Your MiGO app email address |
| Password | Your MiGO app password |

## Integration Options

Open **Settings** → **Devices & services** → **MiGo (Netatmo)** → **Configure**:

| Option | Description | Range | Default |
|--------|-------------|-------|---------|
| Update interval | How often to poll the API | 60 - 3600 seconds | 300 seconds |

Changing the interval reloads the integration automatically.

## Changing credentials

Use **Reconfigure** from the integration entry menu (three dots) to update the email, password or optional OAuth settings. The flow only accepts the account the entry was created for. If authentication expires, Home Assistant starts a **Reauthenticate** repair automatically.

Device-level settings (DHW temperature, hysteresis, heating curve, offsets) are managed through the created entities.

## Entity Configuration

### Climate Entity

The climate entity provides thermostat control:

| Feature | Description |
|---------|-------------|
| HVAC Modes | Off, Heat, Auto |
| Preset Modes | Away, Frost guard, Hot water only, Boost |
| Temperature Range | 7°C - 30°C |
| Temperature Step | 0.5°C |

### Number Entities

Configuration entities for fine-tuning:

| Entity | Range | Step | Description |
|--------|-------|------|-------------|
| DHW Temperature | 45°C - 60°C | 1°C | Domestic hot water setpoint |
| Manual Setpoint Duration | 5 - 720 min | 5 min | Duration for manual temperature changes |
| Temperature Offset | -5.0°C - +5.0°C | 0.5°C | Per-room temperature calibration |
| Hysteresis Threshold | 0.1°C - 2.0°C | 0.1°C | Temperature deadband for heating |

### Switch Entities

Toggle controls:

| Entity | Description |
|--------|-------------|
| DHW Boost | Temporarily boost hot water temperature |
| Heating Anticipation | Enable/disable predictive heating |
| Away Mode | Home-wide Away flag, the same field the climate "Away" preset reads |
| DHW Always On | Forces the boiler to never suspend hot water heating |

### Select Entities

Dropdown selections:

| Entity | Options | Description |
|--------|---------|-------------|
| Active Schedule | (Your schedules) | Select active heating schedule |

## Debug Logging

To enable debug logging, add this to `configuration.yaml`:

```yaml
logger:
  default: warning
  logs:
    custom_components.migo_netatmo: debug
```

This will log all API calls and entity updates, useful for troubleshooting.

## Data Refresh

See [Data Updates](../README.md#data-updates) in the README: how long a change made in the MiGo app takes to show, and how to shorten it.
