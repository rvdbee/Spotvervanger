# Berichten als testmateriaal

In deze map staan berichten zoals ze op Usenet staan: spots, reacties en intrekberichten. `tests/test_berichten.py`
leest elk bestand hier met de onderdelen van de app zelf, en haalt het daarna nog een keer op via een nagemaakte
server, zoals bij een gebruiker. Zo is te zien of de app blijft lezen wat er echt geplaatst is, ook door andere
programma's (Spotnet, Spotweb).

## Wat er staat

- `nagemaakt.json`: geplaatst met Spotvervanger zelf op een nagemaakte server en verzameld met het hulpje. Geen echte
  berichten: de afzender, de sleutel en de teksten zijn verzonnen. Het bestand houdt de test werkend zolang er nog
  geen echte berichten zijn, en laat zien hoe zo'n bestand eruitziet.

## Wat er mag staan

Alleen berichten van iemand die ze zelf heeft geplaatst en ze hiervoor heeft gegeven. Een bestand komt van het hulpje
`tools/eigen_berichten.py` (zie de uitleg bovenin dat bestand): dat haalt alleen de eigen spots, reacties en
intrekberichten nog een keer op bij de Usenet-server van die persoon.

Voordat een bestand hier komt, kijkt iemand het na:

- geen berichten of namen van anderen (een spot van een naamgenoot neemt het hulpje mee als "zelfde naam": die gaat
  eruit);
- geen echte naam, geen e-mailadres;
- alleen de koppen van de lijst in `tests/test_berichten.py` (`ALLOWED`). Koppen die een provider of een verbinding
  kunnen verraden (Path, X-Trace, NNTP-Posting-Host, Organization en dergelijke) laat het hulpje weg; onder
  `dropped` staat alleen welke koppen er waren, niet wat erin stond;
- geen server, gebruikersnaam, wachtwoord of sleutel van de app. Die leest het hulpje wel om in te loggen, maar ze
  komen niet in het bestand.

De test `test_stored_messages_hold_only_what_may_be_public` controleert de koppen bij elk bestand opnieuw. Wat een
mens moet zien (van wie een bericht is, of er een naam in de tekst staat) kan de test niet.

## Opbouw van een bestand

```
{"format": 1, "made": "<datum>", "source": "<waar het vandaan komt>",
 "spots": [...], "comments": [...], "withdrawals": [...], "notes": [...]}
```

Per bericht:

- `head`: de koppen, regel voor regel zoals de server ze gaf (alleen de toegestane);
- `body`: de tekst, regel voor regel;
- `overview`: de regel uit het overzicht van de server (XOVER), bij spots en reacties;
- `dropped`: de namen van de koppen die zijn weggelaten;
- `why`, `hidden`, `sig`, `spot`: wat het hulpje erbij wist (waarom het bericht van de eigenaar is, of de spot in de
  app verborgen was, de uitkomst van de handtekeningcontrole, bij welke spot een reactie hoort);
- `expect` (met de hand toegevoegd bij het nakijken): wat de app eruit moet lezen, bijvoorbeeld titel, afzender,
  categorie en of de handtekening klopt. Zonder `expect` controleert de test alleen het algemene: het bericht is te
  lezen, de handtekening klopt, en de app toont het na ophalen.

De bewaarde berichten worden vanzelf ouder. Daar mag de test niet van omvallen: hij leest ze ook met de klok tien jaar
vooruit.
