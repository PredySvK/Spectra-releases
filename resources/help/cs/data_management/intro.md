# Správa dat

Práce s naměřenými daty a sadami výsledků:

- [Import dat](topic:import/intro) -- přidání složek měření do Data Poolu.
- [Filtrování](topic:filtering/intro) -- zúžení měření podle metadat.
- [Selections](topic:selections/intro) -- uložení a opakované použití vybrané sady měření.
- [Result Pool](topic:results/intro) -- spočtené výsledky uložené v projektu.
- [Dávka](topic:batch/intro) -- výpočet sady výsledků pro mnoho měření najednou.

## Strom Data Poolu

| Vzhled | Význam |
|---|---|
| červeně, přeškrtnuté | soubor už není tam, kde ho projekt čeká; jeho kanály nelze otevřít |
| šedě, nelze přetáhnout | soubor nebo kanál nelze načíst jako časový signál |

Pravé tlačítko na měření:

- **Locate '…'** (jen chybějící soubor): vyberte nové umístění souboru. Projekt si ponechá jeho metadata, opravy jednotek i sady výsledků; složka souboru se načte znovu.
- **Show in File Explorer**, **Copy path**.
- **Remove … from Data Pool**: vyjme měření jen z pracovní sady. Projekt si ponechá jeho metadata, Test Setup i sady výsledků; opětovné přidání složky ho vrátí.

**Metadata fields differ between folders** se ukáže, když jeden název pole znamená ve dvou složkách něco jiného (např. tady sloupec tabulky, tam hlavička souboru). Pole se sloučí; zaškrtnutím ho vyřadíte z Filter panelu (totéž jako vypnout jeho *Active Status*, viz [Metadata](topic:import/metadata)). Odpověď se uloží do projektu.
