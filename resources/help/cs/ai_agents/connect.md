# Připojení klienta

Stačí jednou pro každého klienta. Server Spectry je soubor `spectra-mcp.exe` ve složce, kam je Spectra nainstalovaná, výchozí je `%LOCALAPPDATA%\Programs\Spectra`. Pokud jste při instalaci zvolili jinou složku, použijte níže ji.

## Claude Code, Codex, Cursor

Vložte tento text do chatu agenta a zbytek nechte na něm:

> *Zaregistruj MCP server s názvem `spectra` pro mého uživatele, pro všechny projekty. Jeho příkaz je `%LOCALAPPDATA%\Programs\Spectra\spectra-mcp.exe` bez argumentů; použij celou cestu.*

Potom klienta restartujte.

## Claude desktop

1. V Claude otevřete **Settings › Developer › Edit Config**.
2. Do souboru, který se otevře, přidejte tento text a místo `YOUR-NAME` napište své uživatelské jméno ve Windows. Když soubor už obsahuje `"mcpServers"`, přidejte do něj jen část `"spectra"`.

```json
{
  "mcpServers": {
    "spectra": {
      "command": "C:\\Users\\YOUR-NAME\\AppData\\Local\\Programs\\Spectra\\spectra-mcp.exe"
    }
  }
}
```

3. Soubor uložte a Claude restartujte.

## Ověření

Zeptejte se agenta *„Jaké nástroje Spectry máš?"*. Měl by vypsat nástroje z [AI agenti (MCP)](topic:ai_agents/intro).

## Povolení

Než agent použije nástroj, klient se vás zeptá, zda smí. Nástroje, které jen čtou (Popsat, Najít měření, Vyhodnotit), můžete povolit natrvalo; u nástrojů, které projekt mění, je dobré nechat klienta ptát se.

Co agenti udělali, se zapisuje do `%LOCALAPPDATA%\Spectra\logs`, jeden soubor na každé spuštění. Naměřené hodnoty v logu nikdy nejsou.
