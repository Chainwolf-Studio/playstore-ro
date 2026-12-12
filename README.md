# PlayStore RO

Scanner pentru jocuri Google Play cu țara dezvoltatorului verificată direct în secțiunea About the developer. Nu confundă piața Google Play cu țara dezvoltatorului. Datele fără țară sau categorie de joc confirmată nu sunt exportate.

## Rulare

```sh
python -m pip install -r requirements.txt
python scraper.py --country Romania --limit 100
```

Rezultate: games.csv. Progresul rămâne în scan.sqlite; pentru a continua fără repetarea descoperirii inițiale: `python scraper.py --no-discovery --limit 100`. Adaugă manual candidați cu `--seed com.example.game` sau căutări cu `--query "jocuri romanesti"`.

Catalogul nu este exhaustiv: căutările și categoriile Google Play au acoperire limitată. Interfața publică se poate schimba; erorile de acces sunt raportate și candidații rămân pentru reîncercare. Respectă condițiile serviciului și păstrează o rată moderată a cererilor. Nu colectează adrese complete sau e-mailuri. Pentru alte țări folosește denumirea engleză afișată în Google Play și un fișier SQLite separat.
