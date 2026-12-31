# Evides Tarieven for Home Assistant

English | [Nederlands](README.md)

Unofficial Home Assistant integration that reads the current drinking water tariffs from the public [Evides tariff page](https://www.evides.nl/service/tarieven). Evides is a water company in the south-west of the Netherlands. No account or API key is needed.

This integration is not made or endorsed by Evides. If Evides changes its page, the affected sensors become `unavailable` and you get a notice under **Settings → Repairs**.

## What it does

The page is checked every 24 hours (adjustable). The last known tariffs are stored locally, so the sensors keep working while evides.nl is unreachable, even after a restart.

### Turn of the year

Evides publishes next year's tariffs in December, next to the current ones. The integration reads the year in the heading above each table and keeps using the current year. It switches right after midnight on 1 January.

## Sensors

| Default entity ID | Meaning | Unit |
|---|---|---|
| `sensor.evides_tarieven_fixed_annual_charge` | Fixed (standing) charge per year | € |
| `sensor.evides_tarieven_variable_rate_per_m3` | Variable rate per m³ | €/m³ |
| `sensor.evides_tarieven_water_tax_per_m3` | Dutch water tax (BoL) per m³ | €/m³ |
| `sensor.evides_tarieven_total_rate_per_m3` | Variable rate + water tax | €/m³ |
| `sensor.evides_tarieven_fixed_charge_per_day` | Fixed charge per day | € |
| `sensor.evides_tarieven_last_checked` | Last successful check | timestamp |

All prices include 9% Dutch VAT. The tariff sensors have the attributes `jaar` (tariff year), `jaar_bron` (year source: `pagina` = page, `eerder_jaar` = earlier year, `geschat` = estimated), `bron_url` (source URL) and `laatst_gecontroleerd` (last checked). Home Assistant shows them with English names; use the Dutch keys in templates.

## Energy dashboard

Edit your water meter under **Settings → Dashboards → Energy → Water consumption**, choose **Use an entity with current price** and select `sensor.evides_tarieven_total_rate_per_m3`. The fixed charge is not included.

## Tariff change event

When a tariff changes, the event `evides_tarieven_tarief_gewijzigd` is fired with `gewijzigd` (list of changed tariffs), `oud` (old values), `nieuw` (new values) and `jaar` (year).

## Installation

1. In HACS, open the menu → **Custom repositories** and add `https://github.com/Gtolsma/HA-Unofficial-Evides-Prices` as an **Integration**.
2. Install **Evides Tarieven** and restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration** and choose **Evides Tarieven**.

Without HACS: copy `custom_components/evides_tarieven` to `/config/custom_components/`, restart, and continue with step 3.

Requires Home Assistant 2024.11 or newer. The interval (1 to 720 hours) can be changed with **Configure**.

## Languages

US English (`en`), British English (`en-GB`) and Dutch (`nl`).

## License

MIT, see [`LICENSE`](LICENSE).
