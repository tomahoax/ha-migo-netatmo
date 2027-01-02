# Troubleshooting

This guide helps you resolve common issues with the MiGo integration.

## Authentication Issues

### "Invalid authentication" error

**Symptoms**: Cannot add the integration, authentication fails.

**Solutions**:
1. Verify credentials work in the MiGO mobile app
2. Check you're using the correct app:
   - **Correct**: MiGo
   - **Incorrect**: MiGO Link (different API)
3. Ensure at least one home is configured in the app
4. Try resetting your password in the MiGO app

### Token refresh failures

**Symptoms**: Integration works initially but stops after some time.

**Solutions**:
1. Check Home Assistant logs for token errors
2. Remove and re-add the integration
3. Ensure your account is not locked (try the app)

## Entity Issues

### No entities appear

**Symptoms**: Integration added successfully but no entities are created.

**Solutions**:
1. Check Home Assistant logs for errors:
   ```yaml
   logger:
     logs:
       custom_components.migo_netatmo: debug
   ```
2. Verify thermostat is connected in the MiGO app
3. Check that your home has rooms configured
4. Restart Home Assistant

### Entities show "unavailable"

**Symptoms**: Entities exist but show unavailable state.

**Solutions**:
1. Check your internet connection
2. Verify the MiGO app can connect
3. Check logs for API errors
4. Use Home Assistant's **Update** action (`homeassistant.update_entity`) to force an update

### Changes made in the MiGo app show late

**Symptoms**: A change made in the MiGo app takes up to 5 minutes to show in Home Assistant.

This is the normal update interval. See [Data Updates](../README.md#data-updates) to shorten it or to refresh on demand.

### Temperature not updating

**Symptoms**: Current temperature is stale or incorrect.

**Solutions**:
1. Data refreshes every 5 minutes by default
2. Use Home Assistant's **Update** action (`homeassistant.update_entity`) for an immediate update
3. Check if the thermostat batteries are low
4. Verify RF signal strength is adequate

## Control Issues

### Temperature changes not applied

**Symptoms**: Setting temperature in HA doesn't affect the thermostat.

**Solutions**:
1. Check logs for API errors
2. Verify the same change works in the MiGO app
3. Ensure you're in the correct mode (Manual for direct control)
4. Check if schedule is overriding your setting

### Mode changes reset

**Symptoms**: HVAC mode changes back automatically.

**Solutions**:
1. Check the manual setpoint duration setting
2. In Auto mode, the schedule controls temperature
3. Use Heat mode for manual control

## Network Issues

### API timeout errors

**Symptoms**: Logs show timeout or connection errors.

**Solutions**:
1. Check your internet connection
2. Verify Netatmo services are operational
3. Check if a firewall is blocking `app.netatmo.net`
4. Try increasing the timeout (advanced)

### SSL/TLS errors

**Symptoms**: Certificate or SSL errors in logs.

**Solutions**:
1. Ensure system time is correct
2. Update Home Assistant to latest version
3. Check for proxy interference

## Debug Logging

Enable debug logging to diagnose issues:

```yaml
logger:
  default: warning
  logs:
    custom_components.migo_netatmo: debug
```

Debug logs show the full structure of what the API returns, with personal data
replaced by `**REDACTED**`. What gets replaced: your account email, your home's
GPS coordinates, city and country, the home invitation code, hardware serial
numbers, and the names of your homes, rooms and schedules. What is kept, because
it makes a bug report actionable: device, home, room and module IDs, device types,
and every measurement. The IDs do not contain your name or address, but they are
unique to your installation, and the gateway and thermostat IDs are MAC addresses.

The integration never logs your password or tokens, at any level.

Home Assistant itself writes the title of the integration entry in its log when
the integration cannot start. That title is your account email, unless you
renamed the entry. Entity IDs can also contain the name of your home. Search a
log for both before you share it.

### Raw, unredacted payloads

Only needed to diagnose a field the integration does not yet understand, which on
this undocumented backend does happen. It is a separate logger, so turning the
integration to `debug` does **not** enable it:

```yaml
logger:
  default: warning
  logs:
    custom_components.migo_netatmo: debug
    # Personal data included. Read the warning below.
    custom_components.migo_netatmo.api.raw: debug
```

> [!WARNING]
> With this enabled, your log contains your account email, your home's exact GPS
> coordinates and your home invitation code, repeated on every polling cycle.
> Never attach such a log to a GitHub issue or paste it into a forum. Turn it back
> off once you have what you need, and delete the log afterwards: Home Assistant
> logs are included in full backups and are readable by any add-on with
> configuration access.

### Reading Logs

Look for these patterns:

| Pattern | Meaning |
|---------|---------|
| `API request failed` | Network or API error |
| `Authentication failed` | Credential issue |
| `Token expired` | Need to refresh token |
| `Device not found` | Configuration problem |

## Getting Help

If you can't resolve the issue:

1. Check [existing issues](https://github.com/tomahoax/ha-migo-netatmo/issues)
2. Enable debug logging and capture relevant logs
3. [Open a new issue](https://github.com/tomahoax/ha-migo-netatmo/issues/new/choose) with:
   - Home Assistant version
   - Integration version
   - Relevant logs. Debug logs from the integration are redacted, but
     Home Assistant can add your account email: search for it and remove it.
     If you enabled the raw logger above, do not share those lines
   - A downloaded diagnostics file. Personal data is redacted and ids are replaced
     with aliases such as `gateway_1`. It still contains your weekly schedule, your
     latest daily consumption and, added by Home Assistant, your time zone and the
     list of your custom integrations. Read it before you post it
   - Steps to reproduce
