# Nowy numer na stronie

`scripts/numer.py` robi powtarzalną część importu. Człowiek (albo Claude) sprawdza tylko to,
co skrypt wypisze w „Do sprawdzenia” i „Uwagi”. Nie trzeba czytać plików źródłowych w całości.

## Folder wydania

```text
wydanie_N/
  1. Nazwa działu.docx …          teksty działów: tytuł, treść, po ostatnim tekście osoby biogram „Imię Nazwisko - …”
  Kolejność osób autorskich.docx  osoba, pod nią jej tytuły; tekst bez tytułu: *** [pierwszy wers]
  przedmowa.docx                  (może przyjść później)
  premiera - opis.docx            (może przyjść później)
  teksty krytyków/1.1. …, Nazwisko.docx, 1.2. …   (numer działu . kolejność)
  grafiki/…okładka…, przed…, spis…, „1. …”, „2. …”  (PNG/JPG, mogą mieć numery typu „0.1.”, „6.0.”; szerokość ponad
                                                    1920 px jest zmniejszana, PNG ponad 600 KB zapisywane jako JPEG)
  WYDARZENIE FB….png
  plan.json                       tworzy skrypt
```

Pliki mogą leżeć w podfolderze; liczy się położenie „Kolejność osób autorskich.docx”. Tylko `.docx`:
`.odt` trzeba najpierw zapisać jako `.docx`.

## Kroki

Na gałęzi `preview`, w katalogu strony:

```powershell
python scripts/numer.py plan "<folder wydania>" --numer 6 --nazwa "Tytuł" --data 2027-03-20
```

Przejrzyj listę tekstów (szablon, zakres akapitów, początek i koniec) i popraw `plan.json`.

```powershell
python scripts/numer.py import "<folder wydania>"
```

Gdy dojdą nowe materiały, dołóż pliki do folderu i uruchom `import` jeszcze raz.

```powershell
python scripts/numer.py status "<folder wydania>"
```

Pokazuje, czego brakuje, buduje stronę i sprawdza odnośniki.

## Zasady, których skrypt się trzyma

- Nowe wpisy numeru powstają jako Markdown (`format: markdown`) z polem `kind` (`issue` / `event` / `text`), więc trafiają od razu do odpowiednich kolekcji CMS (**Wydania**, **Wydarzenia**, **Teksty numerów**). Kafelki (`tiles`) i kolejność czytania ◁ ▷ (`readingOrder`) zapisują się na stronie wydania.
- `import` nie nadpisuje istniejących wpisów. Podmienia tylko zaślepki („… w przygotowaniu”,
  „… wkrótce”). Różnice między plikiem a stroną wypisuje; `--nadpisz slug` bierze treść z pliku.
  Ręczne poprawki w CMS są więc bezpieczne.
- Grafiki są wyjątkiem: plik z folderu zawsze zastępuje grafikę o tej samej roli.
- Biogramy istniejących osób zmienia tylko pierwszy import numeru.
- Pliki, których nazwa nie pasuje do żadnej reguły, są wypisane po imporcie. Sprawdź tę listę.
- Jeśli coś w planie się nie zgadza, `import` nie zapisuje nic.
- Odstępy między akapitami i wcięcia są przenoszone. Przypisy, odnośniki
  i obrazy w tekstach nie są; skrypt o nich ostrzega.

## Poprawki w plan.json

Akapity liczone od 0, zakresy domknięte.

| Pole | Do czego |
| :-- | :-- |
| `tresc: [[37,38],[42,132]]` | treść tekstu, np. gdy motto stoi przed tytułem |
| `szablon` | `poem` (wiersz, linie się nie zawijają) albo `review` (proza i proza poetycka) |
| `opcje.kolumny` | wersy łamane w Wordzie długim ciągiem spacji |
| `opcje.odstepy` | pusty wers między akapitami wiersza |
| `opcje.puste_linie` | zachowaj puste linie w prozie |
| `opcje.litania: [od, do]` | akapity prozy sklejone w jeden blok z łamaniem wierszy |
| `opcje.drobne: [od, do]` | motto drobnym drukiem |
| `opcje.naglowki: [..]` | śródtytuły (domyślnie: krótkie, w całości pogrubione akapity) |
| `opcje.recenzja` | tekst trafia też na listę recenzji |
| `pomin: {"plik.docx": [[a,b]]}` | akapity celowo pominięte |
| `biogramy: {"Imię Nazwisko": "…"}` | biogram, którego skrypt nie wyczytał |
| `krytycy: {"Nazwisko": "slug"}` | gdy z nazwy pliku nie da się wskazać profilu |
| `alt: {"okladka": "…"}` | opisy grafik: `okladka`, `przedmowa`, `spis`, `wydarzenie`, slugi działów |

Tekstu, którego tytułu nie ma w pliku działu, skrypt nie wytnie sam: dopisz go ręcznie do
`dzialy[].teksty` (z `"tytul_akapit": null`) i jego slug do `kolejnosc`.

`plan --od-nowa` przelicza granice po zmianie plików. Zachowuje `szablon`, `opcje`, `pomin`,
`biogramy`, `krytycy` i `alt`, ale **nie** ręcznie dopisane teksty ani poprawione `tresc`.

## Przed premierą

- Wpisy numeru nie są ukryte, więc każde scalenie `preview` → `main` publikuje numer.
- Każda grafika potrzebuje opisu alternatywnego, który opisuje to, co na niej jest.
- Danych o dostępności miejsca nie zgadujemy.
- Strona działu bez tekstu krytycznego ma zaślepkę; sprawdź przez `status`.
