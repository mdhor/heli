# helikopter-ntfy

Varsler via [ntfy](https://ntfy.sh) når et helikopter ser ut til å lande på St. Olavs hospital om 20–30 minutter.

## Hvordan det virker
- Henter åpne ADS-B-data (adsb.lol, med airplanes.live og adsb.fi som reserve) innen 100 nm hvert 20. sekund.
- Følger helikoptre (kategori A7 eller kjente helikoptertyper). Luftambulansen sender med kallesignal `DOC`.
- Varsler når et helikopter i fart har kurs mot St. Olavs (kurslinjen passerer nær helipaden), avstanden har minket jevnt i minst 90 s, og beregnet ankomst er under 30 min.
- Logger alle observasjoner, varsler og registrerte landinger i `logs/` som JSONL.

Kjente begrensninger: helikoptre fra Rosten-basen ligger bare 6 km fra St. Olavs og gir kort varsel. Fra sør ligger Rosten og St. Olavs på samme kurslinje, så retur til basen kan gi falske varsler til helikopteret passerer Rosten.

## Kjøre
```
python -m heli.poller --config config.json            # med varsler
python -m heli.poller --config config.json --dry-run  # bare logg
python -m heli.poller --config config.json --test-ntfy
python -m heli.evaluate --log-dir logs --grid         # treff, falske varsler, varslingstid
```
`config.json`: `{"ntfy_topic": "...", "dry_run": false}` (ikke sjekk inn emnet).

## Windows (GT-PCen)
Som administrator: `powershell -ExecutionPolicy Bypass -File windows\install.ps1 -Topic <emne>`.
Installerer Python ved behov og en planlagt oppgave som starter ved oppstart og startes på nytt ved feil.

## GitHub Actions
- `poll.yml`: prøveperiode i skyen, logger til grenen `data`.
- `backtest.yml`: henter adsb.lol sin historikk for valgte dager og lager obs-logger for evaluering.
