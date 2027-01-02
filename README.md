# MiGo (Netatmo) - Integration for Home Assistant

[![License](https://img.shields.io/github/license/tomahoax/ha-migo-netatmo.svg)](https://github.com/tomahoax/ha-migo-netatmo/blob/main/LICENSE)
[![HACS](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/hacs/integration)
[![codecov](https://codecov.io/gh/tomahoax/ha-migo-netatmo/branch/dev/graph/badge.svg)](https://codecov.io/gh/tomahoax/ha-migo-netatmo/tree/dev)

[![Stable](https://img.shields.io/github/v/release/tomahoax/ha-migo-netatmo?label=Stable&color=blue)](https://github.com/tomahoax/ha-migo-netatmo/releases/latest)
[![Stable date](https://img.shields.io/github/release-date/tomahoax/ha-migo-netatmo?label=Stable&color=yellowgreen)](https://github.com/tomahoax/ha-migo-netatmo/releases/latest)
[![Beta](https://img.shields.io/github/v/release/tomahoax/ha-migo-netatmo?include_prereleases&sort=semver&label=Beta&color=orange)](https://github.com/tomahoax/ha-migo-netatmo/releases)
[![Beta date](https://img.shields.io/github/release-date-pre/tomahoax/ha-migo-netatmo?label=Beta&color=yellowgreen)](https://github.com/tomahoax/ha-migo-netatmo/releases)
[![Open Bugs](https://img.shields.io/github/issues/tomahoax/ha-migo-netatmo/bug?label=Open%20Bugs&color=blue)](https://github.com/tomahoax/ha-migo-netatmo/issues?q=is%3Aissue+is%3Aopen+label%3Abug)
[![Pull requests](https://img.shields.io/github/issues-pr/tomahoax/ha-migo-netatmo?label=pull%20requests&color=yellow)](https://github.com/tomahoax/ha-migo-netatmo/pulls)

[![Validate](https://github.com/tomahoax/ha-migo-netatmo/actions/workflows/validate.yaml/badge.svg)](https://github.com/tomahoax/ha-migo-netatmo/actions/workflows/validate.yaml)
[![Release](https://github.com/tomahoax/ha-migo-netatmo/actions/workflows/release.yaml/badge.svg)](https://github.com/tomahoax/ha-migo-netatmo/actions/workflows/release.yaml)

Home Assistant integration for **Saunier Duval** thermostats controlled via the **MiGO** app (Netatmo API).

> [!WARNING]
> This integration is not affiliated with Saunier Duval or Netatmo. The developers take no responsibility for any issues that may occur with your devices following the use of this integration.

## Why this integration?

Many Saunier Duval users in France, Italy, and Spain have tried to use the excellent [myPyllant integration](https://github.com/signalkraft/mypyllant-component) to connect their thermostat to Home Assistant, only to face authentication failures despite valid credentials.

The reason? **The MiGo app uses a completely different API than myVAILLANT**. MiGo authenticates through the Netatmo API (`app.netatmo.net`), while myPyllant uses the Vaillant Identity infrastructure (`identity.vaillant-group.com`). These are two entirely separate and incompatible systems (see [myPyllant issue #336](https://github.com/signalkraft/mypyllant-component/issues/336)).

This integration was created to fill that gap by reverse-engineering the Netatmo API used by the MiGo iOS app.

## Use Cases

- **Energy tracking**: feed the boiler's measured gas and electricity consumption straight into the Home Assistant Energy Dashboard, split between heating and hot water (see [Energy Dashboard Integration](#energy-dashboard-integration)).
- **Remote control**: change the target temperature, switch modes (Auto/Heat/Off), or trigger a DHW boost from the Home Assistant app while away from home, instead of opening the MiGo app.
- **Fixing a miscalibrated room sensor**: use the per-room *Temperature offset* number entity to correct a thermostat that reads a few degrees off, without touching the physical device.
- **Fault alerting**: automate on the *Boiler error* or *eBus error* binary sensors to get a notification the moment something goes wrong, instead of noticing a cold house hours later (see [Automation Examples](#automation-examples)).
- **Presence-based heating**: combine the climate entity's preset modes (Away, Boost) with a Home Assistant presence automation to heat only when someone is actually home.
- **Battery monitoring**: get notified before a thermostat's battery runs out, rather than discovering it stopped reporting.

## Compatibility

> [!IMPORTANT]
> This integration is **ONLY** intended for users of the iOS/Android app:
>
> **[MiGo](https://apps.apple.com/app/migo-your-heating-assistant/id1023682652)**
>
> This integration **DOES NOT WORK** with the **MiGO Link** app (different API).

### How to identify which app you use?

| Application | Icon | This integration |
|-------------|:----:|------------------|
| **MiGo** | <img src="docs/images/migo-app-icon.png" width="40"> | **Compatible** |
| **MiGO Link** | <img src="docs/images/migo-link-app-icon.png" width="40"> | Not compatible |
| **eRELAX** / **vSMART** | - | Not compatible: a user reported that the sign-in is refused |

### Tested boilers

| Boiler | Result | Source |
|--------|--------|--------|
| Saunier Duval Isotwin Condens 25-A | Works | Maintainer |
| Saunier Duval Isotwin Condens 24/30-B | Works | User report, December 2026 |
| Saunier Duval Isotwin Condens (exact model not given) | Works | User report, August 2026 |
| Saunier Duval Duomax Condens F30 90 | Works | User reports, August and November 2026 |
| Saunier Duval ThemaPlus Condens 25-A | Readings work. Changing the mode gave errors with the version of that time, and nobody has reported a new test since | User report, March 2026 |

User reports come from the community and were made with the version available on that date. If your boiler is missing, or if you can test the ThemaPlus Condens again, please [open an issue](https://github.com/tomahoax/ha-migo-netatmo/issues).

## Features

### Device Architecture

This integration creates **two separate devices** in Home Assistant:

1. **Gateway (NAVaillant)** - The main communication hub
   - Connected to your boiler via eBus
   - Provides WiFi connectivity
   - Controls DHW (Domestic Hot Water)

2. **Thermostat (NAThermVaillant)** - The wall-mounted thermostat
   - Connected to the Gateway via RF (radio)
   - Battery powered
   - Measures room temperature
   - Linked to Gateway via `via_device` relationship

### Climate Entity

- Display current temperature
- Set target temperature
- Change mode:
  - **Auto** (Schedule mode)
  - **Heat** (Manual mode)
  - **Off** (Hot water only: heating is off for the whole home, hot water stays on)
- Turning the thermostat on resumes the schedule. Choose Heat for a manual hold.
- Preset modes:
  - **Away** - Away mode
  - **Frost guard** - Minimum temperature protection (real boiler standby)
  - **Hot water only** - MiGo's "DHW only" quick action
  - **Boost** - Forces maximum temperature (30°C) for 1 hour

### Water Heater

- **Hot water** - Gateway, target temperature (45°C - 60°C) and mode:
  - **Eco** follows the active hot water schedule
  - **Performance** keeps hot water always on, like the MiGo app's "Always on" setting

MiGo does not report the water temperature and cannot switch hot water off, so the entity has neither. The DHW boost switch stays separate, because a boost is temporary.

### Sensors

#### Gateway Sensors
- Outdoor temperature
- WiFi signal strength *(disabled by default)*
- Gateway firmware version *(disabled by default)*
- **Boiler mode** - Normal / DHW only / Frost guard quick-action mode (derived)
- **Heating system** - Radiators or underfloor heating, read-only *(disabled by default)*
- **Hot water system** - Instantaneous or storage tank, read-only *(disabled by default)*

#### Thermostat Sensors
- Temperature sensor per room
- Humidity sensor per room (if available)
- Battery level
- RF signal strength *(disabled by default)*
- Thermostat firmware version *(disabled by default)*

> [!NOTE]
> Some entities are *disabled by default*. Signal strengths, firmware versions and
> installed equipment are of no use to most users, the requested flow temperature
> costs one more request per update, and a few others repeat a setting that another
> entity has. They are still created, just switched off. To turn one on, open it from the device page and use **Enable**, or
> go to **Settings** → **Devices & services** → **Entities**, filter on
> **Disabled**, and enable it there. Your choice is remembered and is not undone by
> integration updates.

#### Energy Consumption
- **Gas for heating** / **Gas for hot water** - Measured gas consumption in kWh, per day
- **Electricity for heating** / **Electricity for hot water** - The boiler's own electricity use in kWh, per day
- **Daily boiler runtime** - Boiler operation time in seconds
- **Requested flow temperature** - Heating water temperature the thermostat asks the boiler for, in °C. It is 0 when it asks for no heating, and it is not a measured water temperature *(disabled by default: it costs one more request per update, only made while the sensor is enabled)*

The four energy sensors are `device_class: energy` in kWh and go directly into the Energy Dashboard. The runtime sensor cannot: see [Energy Dashboard Integration](#energy-dashboard-integration)

### Switches

- **DHW boost** (hot water boost) - Gateway
- **Heating anticipation** (enable/disable) - Home setting, in the Configuration card
- **Away mode** (enable/disable) - Gateway, writes the same home-level flag as the climate "Away" preset
- **DHW always on** *(disabled by default on new installs: the Hot water entity has it as its mode)* - Gateway, matches the MiGo app's "Toujours activée" DHW setting: forces the boiler to never suspend hot water heating, overriding the active schedule's per-slot production setting

### Date/Time

- **Manual hold until** - when the manual temperature of a room ends and its schedule resumes. Empty when there is no manual hold. Pick another time, up to 12 hours ahead, to make the current hold shorter or longer without changing its temperature or the default duration
- **Away until** - set a return date/time when leaving, matching the MiGo app's own option. Activates Away and sets the return time in one action; separate from the plain Away switch above, which stays indefinite. Reads back from the API, so it survives a Home Assistant restart and reflects a return time set directly in the MiGo app. Toggling the Away switch (either direction) clears it back to empty (server-side too) - Home Assistant's date/time picker has no clear option of its own

### Number Controls (Configuration)

#### Gateway Controls
- **DHW temperature** (45°C - 60°C) *(disabled by default on new installs: the Hot water entity has it)*
- **Hysteresis threshold** (0.1°C - 2.0°C)
- **PID period** (2 - 7 minutes) - Only while the advanced heating algorithm is selected

#### Home Controls
- **Manual setpoint duration** (5 min - 12 hours)

#### Room Controls
- **Temperature offset** per room (-5.0°C to +5.0°C)

### Binary Sensors

#### Gateway Binary Sensors
- eBus error
- Boiler error
- Maintenance required, water pressure warning and internal boiler fault, which tell you what a boiler error is about
- **Away mode** (read-only, same state as the switch) *(disabled by default on new installs)*
- **Scheduled DHW** - hot water state for the currently active schedule time slot
- Device reachable - tells a lost gateway apart from a thermostat that lost its radio link

#### Thermostat Binary Sensors
- Boiler status (running/idle)
- **Preheating** - the thermostat is heating early to reach the next scheduled temperature on time (needs Heating anticipation)
- Device reachable

### Select

- Active schedule (see [Weekly scheduling](#weekly-scheduling) for finer control)
- **Heating algorithm** - Gateway, simple (hysteresis) or advanced (PID), as in the MiGo app

### Calendar

- **Heating programme** - the active weekly schedule of the home, with the profile name and temperature of each time slot. It is read-only and shows what is scheduled, not a manual change, Boost or Away

The calendar appears for a home with one heating room and a timetable with fixed times. Use it in calendar cards, or as a trigger for automations that should run when a slot starts.

### Read the weekly schedule

To see when the heating or hot water will change next, run **MiGo (Netatmo) → Get weekly schedule** in Developer Tools → Actions. Select your **Active schedule** entity. The action reads the last completed update without contacting MiGo or changing the timetable.

```yaml
action: migo_netatmo.get_weekly_schedule
target:
  entity_id: select.my_home_gateway_active_schedule
response_variable: week
```

In a script, `week` contains a result for each targeted entity. In this example the temperature changes to 20.5 °C on Monday at 07:00. Hot water starts an hour earlier.

```yaml
select.my_home_gateway_active_schedule:
  heating:
    - {minute_of_week: 0, temperature: 18}
    - {minute_of_week: 420, temperature: 20.5}
  hot_water:
    - {minute_of_week: 360, enabled: true}
    - {minute_of_week: 1320, enabled: false}
```

Each list runs from Monday 00:00 in local time (`minute_of_week: 0`). The last setting carries over until the first change of the next week. Heating and hot water can have different change times. If MiGo has no linked or selected hot water schedule, `hot_water` is `null`.

The action supports fixed times for a single heating room and at most one hot water module. It reports an error for ambiguous or incomplete timetables and sunrise or sunset rules.

## Configuration Options

After installation, you can configure the integration options:

1. Go to **Settings** → **Devices & services**
2. Find **MiGo (Netatmo)** and click **Configure**
3. Adjust the following settings:

| Option | Description | Range | Default |
|--------|-------------|-------|---------|
| **Update interval** | How often to poll the API for updates | 60 - 3600 seconds | 300 seconds (5 min) |

> [!TIP]
> This is the longest time before a change made in the MiGo app shows in Home Assistant. See [Data Updates](#data-updates) before you lower it.

### Changing credentials

Credentials are no longer edited in the options dialog. To change your email, password or OAuth settings:

1. Go to **Settings** → **Devices & services** → **MiGo (Netatmo)**
2. Open the entry menu (three dots) and select **Reconfigure**

If your password expired, Home Assistant shows a **Reauthenticate** repair instead; follow it to re-enter the password.

## Data Updates

MiGo does not tell Home Assistant when something changes, so the integration reads your account at a regular interval (**cloud polling**). This gives two cases:

- A change made in Home Assistant shows at once.
- A change made in the MiGo app or on the thermostat shows at the next refresh, so after **5 minutes at most** by default.

### Seeing app changes sooner

Lower the **Update interval** in the [configuration options](#configuration-options). 120 seconds is a good compromise. Every installation shares the MiGo app's access to the service, and MiGo refuses requests when there are too many, so avoid 60 seconds unless you need it.

| Update interval | Requests per hour, about |
|---|---|
| 300 seconds (default) | 38 |
| 120 seconds | 92 |
| 60 seconds | 182 |

These figures are for one home with one gateway. The requested flow temperature sensor, disabled by default, adds one request per refresh.

To refresh once, for example right after a change in the app, call the `homeassistant.update_entity` action on any MiGo entity. All entities are refreshed together. This button does it from a dashboard (replace the entity ID with yours):

```yaml
type: button
name: Refresh MiGo
icon: mdi:refresh
tap_action:
  action: perform-action
  perform_action: homeassistant.update_entity
  data:
    entity_id: climate.my_thermostat
```

### What a refresh reads

1. Homes, rooms, devices and schedules (`/api/homesdata`).
2. Real-time status (`/api/homestatus`): room temperatures, setpoints, connectivity and boiler status.
3. Module configuration (`/syncapi/v1/getconfigs`): hot water temperature and similar settings.
4. Energy and boiler runtime (`/api/getmeasure`), every 30 minutes only, and at each refresh in the last half hour of the day. These are daily totals. A manual refresh does not read them sooner.

If a refresh fails (network issue, expired token), affected entities go `unavailable` and the failure is logged once. They recover at the next successful refresh.

## Installation

### HACS (Recommended)

[HACS](https://hacs.xyz/) (Home Assistant Community Store) is the recommended way to install this integration.

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=tomahoax&repository=ha-migo-netatmo&category=integration)

1. Click the button above to add this custom repository to HACS
2. Install the **MiGo (Netatmo)** integration from HACS
3. **Restart Home Assistant** (Settings → System → Restart)

<details>
<summary>Manual HACS installation (if button doesn't work)</summary>

#### Prerequisites

- HACS must be installed in your Home Assistant instance
- If you don't have HACS yet, follow the [official HACS installation guide](https://hacs.xyz/docs/use/)

#### Step 1: Add the custom repository

1. Open Home Assistant and go to **HACS** in the sidebar
2. Click on **Integrations**
3. Click the **⋮** (three dots menu) in the top right corner
4. Select **Custom repositories**
5. In the dialog that opens:
   - **Repository**: `https://github.com/tomahoax/ha-migo-netatmo`
   - **Category**: Select `Integration`
6. Click **Add**

#### Step 2: Install the integration

1. Still in HACS → Integrations, click **+ Explore & Download Repositories**
2. Search for **"MiGo"** or **"MiGo Netatmo"**
3. Click on the integration in the search results
4. Click **Download** in the bottom right corner
5. Select the latest version and click **Download**
6. **Restart Home Assistant** (Settings → System → Restart)

</details>

### Configure the integration

After restart:

1. Go to **Settings** → **Devices & services**
2. Click **+ Add Integration**
3. Search for **"MiGo"**
4. Enter your MiGO app credentials (email and password)
5. Click **Submit**

Your devices should now appear in Home Assistant!

### Advanced Configuration

You can optionally provide custom OAuth credentials:

- **Client ID** (optional) - Custom OAuth client ID
- **Client Secret** (optional) - Custom OAuth client secret

Leave these empty to use the default MiGO app credentials.

> [!NOTE]
> The default client ID/secret are the MiGO iOS app's own OAuth credentials
> (extracted through reverse engineering, see [Technical Details](#technical-details)),
> not per-user secrets. They are committed in `const.py` and world-readable, and are
> required for this unofficial integration to authenticate at all. They do not grant
> access to any account by themselves: authentication still requires your own MiGO
> username and password. Use the advanced fields above only if you have your own
> client credentials and prefer not to rely on the bundled ones.

> [!NOTE]
> Home Assistant stores your MiGO password unencrypted in its `.storage` folder, as
> it does for other integrations. Backups contain it too, so keep them encrypted or
> in a safe place.

### Switching to a pre-release (dev) build

Development happens on the `dev` branch, and pre-releases are published from it so
you can try changes before they reach a stable version. HACS cannot install a git
branch directly, only published versions, so `dev` reaches you as a pre-release tag
such as `v1.0.0-beta3`.

Pre-releases are hidden by default, so nothing changes unless you opt in. Since
HACS 2.0, that opt-in is a disabled Home Assistant **switch entity** HACS creates
for every tracked repository - not a toggle inside the HACS dialog itself, so it
will not show up there no matter how long you look.

**To switch to a pre-release:**

1. Go to **Settings** → **Devices & services** → **Entities** and search for
   `migo` (or `pre_release`) to find the disabled switch entity for this
   integration, something like `switch.migo_netatmo_pre_release`
2. Open it, then its settings (gear icon) → **Enable**, and give Home Assistant
   a few seconds to register the change
3. In **HACS** → **Integrations** → **MiGo (Netatmo)**, open the **⋮** menu and
   choose **Redownload** so HACS re-checks releases with the switch now on
4. Under **Need a different version?**, the **Version** dropdown should now list
   the pre-release tags (the ones with a `-beta` suffix) - pick one and confirm
5. **Restart Home Assistant**

**To go back to a stable build**, repeat step 3-5 and pick the highest version
without a `-beta` suffix. Turning the switch back off stops new pre-releases from
being offered, but does not by itself downgrade what you already installed.

> [!NOTE]
> Your configuration, entities and history are untouched by switching versions: only
> the integration's files are replaced. Downgrading is safe as long as the stable
> version you return to is one you ran before.

> [!WARNING]
> Pre-releases are for testing. They are expected to work, but they have not been
> through a stable release cycle. If you hit a problem, please
> [open an issue](https://github.com/tomahoax/ha-migo-netatmo/issues) mentioning the
> exact version, then switch back to the latest stable build.

### Manual Installation

If you prefer not to use HACS, note that each release publishes two different
archives and they have different layouts:

- **`migo_netatmo.zip`** (release asset) - the integration's files at the archive
  root, which is the layout HACS requires
- **`Source code (zip)`** (generated by GitHub) - the whole repository, including
  the `custom_components/migo_netatmo/` folder

Using the release asset:

1. Download `migo_netatmo.zip` from the [latest release](https://github.com/tomahoax/ha-migo-netatmo/releases)
2. Create a `migo_netatmo` folder inside your Home Assistant `config/custom_components/` directory
3. Extract the archive's contents into that folder, so that `manifest.json` sits directly in it
4. Restart Home Assistant
5. Configure the integration via Settings → Devices & services → Add Integration

Using the source archive instead, extract it and copy its
`custom_components/migo_netatmo` folder into your `config/custom_components/`
directory, then restart and configure as above.

## Removing the Integration

1. Go to **Settings** → **Devices & services**
2. Find **MiGo (Netatmo)** and open the entry menu (three dots)
3. Select **Delete**

This removes the config entry along with its devices and entities from Home Assistant. There is nothing to unpair physically: this integration connects to your MiGO account over the cloud API, it does not hold a device pairing.

If you installed via HACS and want to remove the integration files too, remove it from HACS → Integrations after deleting the config entry. If you installed manually, delete the `custom_components/migo_netatmo` folder and restart Home Assistant.

Deleting the Home Assistant integration does **not** revoke access on the MiGO side; your account credentials remain valid for the MiGO app itself. There is no per-integration access token to revoke separately since authentication uses your regular MiGO username and password.

## Energy Dashboard Integration

The boiler reports what it actually consumed, so four sensors go straight into the
Energy dashboard with no template and no estimation:

| Sensor | What it measures |
|--------|------------------|
| **Gas for heating** | Gas burned for space heating, per day |
| **Gas for hot water** | Gas burned for domestic hot water, per day |
| **Electricity for heating** | The boiler's own electricity use for heating |
| **Electricity for hot water** | The boiler's own electricity use for hot water |

All four are `device_class: energy` in kWh, which is what the dashboard accepts.

1. Go to **Settings** → **Dashboards** → **Energy**
2. Under **Gas consumption**, add **Gas for heating**, then add **Gas for hot
   water** as a second source. Home Assistant allows several, so you keep the
   split the MiGO app shows rather than one merged figure
3. Under **Individual devices**, add the two electricity sensors

> [!CAUTION]
> **The two gas sensors also appear in the electricity picker. Do not add them
> there.** Doing so would count your gas as electricity.
>
> This is unavoidable rather than a mistake in this integration. Home Assistant
> accepts `device_class: energy` for both its electricity and its gas sources
> (`GAS_USAGE_DEVICE_CLASSES` includes `ENERGY`), and a gas source measured in kWh
> has no other device class available: `device_class: gas` requires a **volume**
> unit such as m³. Your boiler reports energy, not volume, and converting would
> mean guessing a calorific value, which is exactly the estimate these sensors
> exist to avoid. So Home Assistant cannot tell that this particular energy is
> gas. Only you can.
>
> If you already added one under electricity, remove it there: past statistics
> stay attributed to electricity until you do.

> [!NOTE]
> They will not appear in either picker immediately. It is populated from
> long-term statistics rather than from live entities, which is why entities marked
> *"Entity without state"* can show up in it while a brand-new sensor does not.
> Statistics are compiled hourly, so give it an hour before concluding something is
> wrong.

> [!TIP]
> Entity IDs are generated from the **translated** sensor name, so they follow your
> Home Assistant language. On a French instance the gas heating sensor is
> `sensor.migo_gateway_gaz_pour_le_chauffage`, not the English form used in examples
> here. Check yours in **Developer tools** → **States**.

### What about the boiler runtime sensor?

**Daily boiler runtime** measures *time*, in seconds, so it can never be an Energy
dashboard source: the dashboard requires `device_class: gas` (m³, ft³, L) or
`device_class: energy` (kWh). It is still useful on its own, for seeing how hard the
boiler is working, and `state_class: total_increasing` gives it long-term
statistics. Use the four energy sensors above for the Energy dashboard.

If your boiler reports no energy data, the four sensors stay *unknown*. In that case
you can fall back to estimating from runtime, though it assumes the boiler draws its
full rated output whenever it fires, which a modulating boiler does not:

```yaml
template:
  - sensor:
      - name: "Estimated Gas Consumption"
        unique_id: migo_estimated_gas_consumption
        unit_of_measurement: "kWh"
        device_class: energy
        state_class: total_increasing
        state: >
          {% set runtime_seconds = states('sensor.my_home_gateway_daily_boiler_runtime') | float(0) %}
          {% set boiler_power_kw = 25 %}  {# Adjust to your boiler's rated output #}
          {{ (runtime_seconds / 3600 * boiler_power_kw) | round(2) }}
```

Adjust the entity ID: the example uses this integration's default naming,
`<home>_<device>_...`, and yours will differ if your home or gateway is named
differently. Check it in **Developer tools** → **States**.

## Weekly scheduling

The *Active schedule* select switches between the schedules you created in the MiGo app. This integration does not edit their content. To build a more detailed weekly programme in Home Assistant, use one of these integrations with your MiGo `climate` entity:

- [Velair](https://github.com/cgonfer/velair) has a weekly schedule editor for existing `climate` entities, with profiles and templates.
- [Versatile Thermostat](https://www.versatile-thermostat.org) adds presets and presence, window and motion management on top of a `climate` entity (its `over_climate` type). Its documentation recommends a separate [graphical scheduler](https://github.com/jmcollin78/versatile_thermostat/blob/main/documentation/en/additions.md#a-graphical-scheduler-recommended) for weekly programmes.

Before you start, keep in mind how MiGo handles a temperature set from Home Assistant:

- It is temporary. It ends after the *Manual setpoint duration* (5 minutes to 12 hours), then MiGo goes back to its own active schedule. Set this duration to its maximum of 720 minutes.
- A time slot longer than 12 hours needs its temperature sent again. You can also select a MiGo schedule with a single constant temperature, so that the fallback value is one you chose.
- Use only one scheduler per `climate` entity. Two of them would overwrite each other's temperatures.
- Hot water keeps following the schedule set in the MiGo app.

These are independent projects. Report scheduling problems to them, and problems with the MiGo entities here.

## Automation Examples

Entity IDs below follow this integration's default naming (`<home>_<device>_<sensor>`); adjust them to match your own home and device names.

### Notify on low thermostat battery

```yaml
automation:
  - alias: "MiGo: low thermostat battery"
    trigger:
      - trigger: numeric_state
        entity_id: sensor.my_home_thermostat_battery
        below: 15
    action:
      - action: notify.mobile_app_your_phone
        data:
          title: "Thermostat battery low"
          message: "{{ trigger.to_state.name }} is at {{ trigger.to_state.state }}%."
```

### Notify on boiler error

```yaml
automation:
  - alias: "MiGo: boiler error"
    trigger:
      - trigger: state
        entity_id: binary_sensor.my_home_gateway_boiler_error
        to: "on"
    action:
      - action: notify.mobile_app_your_phone
        data:
          title: "Boiler error"
          message: "The MiGo gateway reported a boiler error."
```

### Notify on eBus communication error

```yaml
automation:
  - alias: "MiGo: eBus error"
    trigger:
      - trigger: state
        entity_id: binary_sensor.my_home_gateway_ebus_error
        to: "on"
    action:
      - action: notify.mobile_app_your_phone
        data:
          title: "MiGo communication error"
          message: "The gateway lost communication with the boiler over eBus."
```

### Switch to Away mode when everyone leaves

```yaml
automation:
  - alias: "MiGo: away mode when nobody home"
    trigger:
      - trigger: state
        entity_id: zone.home
        to: "0"
    action:
      - action: climate.set_preset_mode
        target:
          entity_id: climate.my_home_thermostat
        data:
          preset_mode: away
```

## Troubleshooting

### Authentication failed

- Verify that your credentials work in the MiGO app
- Make sure you are using the correct app (MiGo. Your Heating Assistant, not MiGO Link)
- Check that at least one home is configured in your account

### No entities appear

- Check Home Assistant logs for errors
- Verify that your thermostat is properly connected in the MiGO app

### Two devices not showing

- Make sure you have both a gateway (NAVaillant) and thermostat (NAThermVaillant) in your MiGO setup
- The integration will only create devices for modules found in the API response

### Enable debug logs

Add this to your `configuration.yaml` and restart Home Assistant:

```yaml
logger:
  default: warning
  logs:
    custom_components.migo_netatmo: debug
```

## Technical Details

This integration uses the Netatmo API (`app.netatmo.net`) which is the backend for the MiGO app. It was developed through reverse engineering of the iOS app to provide a Home Assistant integration for users who cannot use the myVAILLANT/MiGO Link ecosystem.

### API Endpoints Used

| Endpoint | Purpose |
|----------|---------|
| `/oauth2/token` | Authentication |
| `/api/homesdata` | Home structure and configuration |
| `/api/homestatus` | Real-time status |
| `/api/getmeasure` | Historical data and consumption |
| `/syncapi/v1/getconfigs` | DHW temperature, DHW always-on (config values not in homesdata/homestatus) |
| `/api/setstate` | Control room temperature and DHW |
| `/api/sethomedata` | Home settings (anticipation, duration, global mode, Away with return time, `temperature_control_mode`) |
| `/api/switchhomeschedule` | Switch active schedule |
| `/syncapi/v1/setconfigs` | DHW temperature, DHW always-on |
| `/api/setroommeasureoffset` | Temperature offset per room |
| `/api/changeheatingalgo` | Hysteresis settings |
| `/api/changepidperiod` | PID period |
| `/api/changeheatingcurve` | Heating curve (slope) |
| `/api/setheatingsystem` | Heating system type (no entity exposes this yet) |

## Contributing

Contributions are welcome! Please feel free to submit a Pull Request.

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

This integration is provided as-is, without warranty. Use at your own risk.
