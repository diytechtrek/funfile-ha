# FunFile Seedbox IP for Home Assistant

A Home Assistant integration that keeps the seedbox IP list on your FunFile
account in step with your home's public IP, so torrents keep working when your
ISP changes your address.

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=diytechtrek&repository=funfile-ha&category=integration)

## Features

- Checks your public IP on a schedule, from lookup services or from any Home Assistant entity (such as your router's WAN IP sensor, which it also watches for changes)
- Adds the new IP and removes the old one, or replaces the whole list
- Keeps addresses you list (a remote seedbox, say) untouched
- Entities: **Public IP**, **Seedbox IPs**, **Last IP change**, **Public IP registered**, and **Update IP now** and **Refresh list** buttons
- Actions: `funfile.update_ip`, `funfile.refresh_list`, `funfile.add_ips`, `funfile.remove_ips`, `funfile.replace_ips`
- An event, `funfile_ip_updated`, each time it changes your list
- Can run in check-only mode, so updates happen only when you (or an automation) say so

## Install

**Marketplace (Home Assistant 2026.11 and later):** use the button above, or go
to **Settings → Marketplace**, add this repository from its link, then install
**FunFile Seedbox IP** and restart Home Assistant.

**Manually:** copy `custom_components/funfile` into your Home Assistant
`config/custom_components/` folder and restart.

Then go to **Settings → Devices & services → Add integration → FunFile Seedbox IP**
and enter your API key and secret. Change how it updates under the integration's
**Configure** button.

## Options

| Option | Default | What it does |
|---|---|---|
| Update FunFile automatically | on | Off: only check the IP; send it when you press the button or run `funfile.update_ip`. |
| Update mode | Add | **Add**: add your new IP, leave the rest. **Replace**: overwrite the list with your current IP plus the IPs to keep. |
| Remove the previous IP | on | In add mode, remove the IP this integration added before. IPs you added yourself are never touched. |
| IPs to keep | | Comma separated; never removed, always included in replace mode. |
| Where to get the public IP | Lookup services | Or a Home Assistant entity holding your public IP. |
| Include IPv6 | off | Also register your public IPv6 address (lookup services only). |
| Check interval | 10 min | How often your public IP is checked. This asks the IP lookup service (or reads your entity), not FunFile. |
| Re-read the FunFile list | Every 6 hours | Never, or every 1, 6, 12 or 24 hours. How often your seedbox list is read from FunFile while your IP stays the same, to notice edits made on the website. |

## Entities

| Entity | Shows |
|---|---|
| `sensor.funfile_public_ip` | Your public IP (all detected addresses in `ip_addresses`) |
| `sensor.funfile_seedbox_ips` | Number of IPs on FunFile; attributes `ip_addresses`, `managed_ips`, `keep_ips` |
| `sensor.funfile_last_ip_change` | When this integration last changed your list |
| `binary_sensor.funfile_public_ip_registered` | On when your current public IP is on the list |
| `button.funfile_update_ip_now` | Checks your public IP now and makes sure it is on FunFile |
| `button.funfile_refresh_list` | Reads your seedbox list from FunFile now, without changing anything |

## Examples

Notify when the list changes:

```yaml
automation:
  - alias: FunFile IP updated
    triggers:
      - trigger: event
        event_type: funfile_ip_updated
    actions:
      - action: notify.notify
        data:
          message: "FunFile seedbox IP is now {{ trigger.event.data.new_ips | join(', ') }}"
```

Warn when your IP is not registered (for example in check-only mode):

```yaml
automation:
  - alias: FunFile IP not registered
    triggers:
      - trigger: state
        entity_id: binary_sensor.funfile_public_ip_registered
        to: "off"
        for: "00:15:00"
    actions:
      - action: notify.notify
        data:
          message: "Your public IP is not on your FunFile seedbox list."
```

Add an address by hand:

```yaml
action: funfile.add_ips
data:
  ips: "81.2.69.10"
```

## How often FunFile is contacted

- **Your IP changes** (or your current IP is missing from the last list read): a read, an add, a remove of the old IP if needed, and a read to update the sensors.
- **Your IP stays the same:** one read per "Re-read the FunFile list" period; none if it is set to **Never**.
- **Restarts** do not trigger a read: the last list is remembered.
- **Setup, re-entering credentials, the buttons and the actions** contact FunFile when you use them. **Refresh list** (`funfile.refresh_list`) is a single read and never changes your list.

With **Never**, edits you make on the FunFile website are not noticed until your IP next changes or you press **Refresh list**.

## Notes

- While automatic updates are on, your current public IP is always kept on the
  list: if you remove it by hand, the next check adds it back. If FunFile still
  does not list it after the integration sent it (for example because the list is
  full), it waits an hour before sending it again; **Update IP now** retries at once.
- While FunFile cannot be reached or returns errors, the time between checks doubles
  after each failure, up to an hour, and returns to normal once FunFile answers.

## Security

- Your secret is never sent: it only signs requests. It is not logged.
- Requests go only to `https://www.funfile.org/api`, over HTTPS, and redirects are never followed.
- Only public IP addresses are accepted (no private, local, carrier-grade NAT or reserved ranges).
- Your public IP is trusted only when two independent lookup services agree on it.
- `funfile.add_ips`, `funfile.remove_ips` and `funfile.replace_ips` are for administrators only.
  Automations and scripts can still use them.
- The IP entity must be a sensor, which other Home Assistant users cannot change.
- No more than 20 requests a minute are sent to FunFile, whatever triggers them.
- Stored IPs are checked again when loaded, and control characters are removed from
  the list FunFile returns, so neither can forge log lines or entity values.
- Home Assistant stores the API key and secret in its configuration, as it does for
  every integration, so they are also in your backups. Keep those private.

## Credits and license

Request signing follows the
[FunFile API CLI](https://github.com/FunFile-FF/funfile_api).
Like that project, this integration is licensed under the GNU GPL v3.0; see `LICENSE`.
