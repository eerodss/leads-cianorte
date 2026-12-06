#!/usr/bin/env python3
"""Lead catcher para Cianorte-PR.

Busca negócios no Google Places (API nova), guarda tudo em leads.db e gera
leads.html (página para abrir no navegador) + leads.csv (para Excel).

Filtros padrão:
  - sem limite de nota nem de avaliações (use --min-nota e --max-avaliacoes para limitar)
  - sem site próprio (site só de Instagram/Facebook/WhatsApp conta como "sem site")

Chave da API: variável de ambiente GOOGLE_PLACES_API_KEY ou arquivo chave_api.txt
ao lado deste script.

Uso:
  python lead_catcher.py
  python lead_catcher.py --min-nota 4.5 --max-avaliacoes 15
"""

import argparse
import csv
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

PASTA = Path(__file__).resolve().parent
BANCO = PASTA / "leads.db"
HTML = PASTA / "leads.html"
CSV = PASTA / "leads.csv"
CHAVE_ARQUIVO = PASTA / "chave_api.txt"

API_URL = "https://places.googleapis.com/v1/places:searchText"
CAMPOS = [
    "id", "displayName", "formattedAddress", "nationalPhoneNumber", "rating",
    "userRatingCount", "websiteUri", "googleMapsUri", "businessStatus",
]
MASCARA = ",".join([f"places.{c}" for c in CAMPOS] + ["nextPageToken"])

REDES_SOCIAIS = ("instagram.com", "facebook.com", "wa.me", "api.whatsapp.com", "linktr.ee", "tiktok.com")
MAX_PAGINAS = 3  # cada página traz até 20 resultados; 3 páginas = até 60 por termo

CATEGORIAS = [
    "restaurante", "lanchonete", "pizzaria", "padaria", "barbearia", "salão de beleza",
    "manicure", "academia", "oficina mecânica", "auto elétrica", "lava rápido",
    "pet shop", "clínica veterinária", "dentista", "clínica estética", "farmácia",
    "loja de roupas", "loja de calçados", "material de construção", "loja de eletrônicos",
    "loja de móveis", "conserto de celular", "informática", "contabilidade", "advocacia",
    "imobiliária", "escola de idiomas", "hotel", "pousada", "floricultura", "papelaria",
    "ótica", "fisioterapia", "estética automotiva", "loja de bicicletas", "gráfica",
]

COLUNAS = ["nome", "categoria", "nota", "avaliacoes", "site", "so_redes",
           "telefone", "endereco", "maps", "primeira_vez",
           "ig_usuario", "ig_ultimo_post", "ig_status"]


def carregar_chave():
    chave = os.environ.get("GOOGLE_PLACES_API_KEY", "").strip()
    if not chave and CHAVE_ARQUIVO.exists():
        chave = CHAVE_ARQUIVO.read_text(encoding="utf-8-sig").strip()
    if not chave:
        sys.exit("Chave não encontrada. Defina GOOGLE_PLACES_API_KEY ou crie chave_api.txt ao lado do script.")
    return chave


def buscar_termo(termo, cidade, chave):
    lugares, token = [], None
    for _ in range(MAX_PAGINAS):
        corpo = {"textQuery": f"{termo} em {cidade}", "languageCode": "pt-BR",
                 "regionCode": "BR", "pageSize": 20}
        if token:
            corpo["pageToken"] = token
        req = urllib.request.Request(
            API_URL,
            data=json.dumps(corpo).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "X-Goog-Api-Key": chave,
                     "X-Goog-FieldMask": MASCARA},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                dados = json.load(resp)
        except urllib.error.HTTPError as e:
            detalhe = e.read().decode("utf-8", "replace")
            if e.code in (400, 401, 403):
                sys.exit(f"Erro da API ({e.code}): {detalhe}")
            print(f"  aviso: falha em '{termo}' ({e.code}), pulando", flush=True)
            break
        lugares += dados.get("places", [])
        token = dados.get("nextPageToken")
        if not token:
            break
        time.sleep(2)  # o próximo token demora um pouco para valer
    return lugares


def e_rede_social(site):
    return bool(site) and any(r in site for r in REDES_SOCIAIS)


def qualifica(lugar, min_nota=None, max_avaliacoes=None):
    if lugar.get("businessStatus", "OPERATIONAL") != "OPERATIONAL":
        return False
    nota = lugar.get("rating")
    if min_nota is not None and (nota is None or nota < min_nota):  # sem nota não passa no filtro de nota
        return False
    if max_avaliacoes is not None and lugar.get("userRatingCount", 0) > max_avaliacoes:
        return False
    site = lugar.get("websiteUri", "")
    return not site or e_rede_social(site)


def para_linha(lugar, categoria):
    site = lugar.get("websiteUri", "")
    return {
        "id": lugar["id"],
        "nome": lugar.get("displayName", {}).get("text", ""),
        "categoria": categoria,
        "nota": lugar.get("rating"),
        "avaliacoes": lugar.get("userRatingCount", 0),
        "site": site,
        "so_redes": int(e_rede_social(site)),
        "telefone": lugar.get("nationalPhoneNumber", ""),
        "endereco": lugar.get("formattedAddress", ""),
        "maps": lugar.get("googleMapsUri", ""),
    }


def abrir_banco():
    con = sqlite3.connect(BANCO)
    con.execute("""CREATE TABLE IF NOT EXISTS leads (
        id TEXT PRIMARY KEY, nome TEXT, categoria TEXT, nota REAL, avaliacoes INTEGER,
        site TEXT, so_redes INTEGER, telefone TEXT, endereco TEXT, maps TEXT,
        primeira_vez TEXT, ultima_vez TEXT)""")
    for coluna in ("ig_usuario", "ig_ultimo_post", "ig_status"):  # bancos antigos ganham as colunas do Instagram
        try:
            con.execute(f"ALTER TABLE leads ADD COLUMN {coluna} TEXT")
        except sqlite3.OperationalError:
            pass
    return con


def salvar(con, linhas, agora):
    for l in linhas:
        con.execute("""INSERT INTO leads (id, nome, categoria, nota, avaliacoes, site, so_redes,
                           telefone, endereco, maps, primeira_vez, ultima_vez)
                       VALUES (:id, :nome, :categoria, :nota, :avaliacoes, :site, :so_redes,
                           :telefone, :endereco, :maps, :agora, :agora)
                       ON CONFLICT(id) DO UPDATE SET
                           nome=excluded.nome, categoria=excluded.categoria, nota=excluded.nota,
                           avaliacoes=excluded.avaliacoes, site=excluded.site, so_redes=excluded.so_redes,
                           telefone=excluded.telefone, endereco=excluded.endereco, maps=excluded.maps,
                           ultima_vez=excluded.ultima_vez""",
                    {**l, "agora": agora})


def consultar(con, agora):
    cur = con.execute(f"SELECT {', '.join(COLUNAS)} FROM leads WHERE ultima_vez = ? "
                      "ORDER BY nota DESC, avaliacoes ASC", (agora,))
    linhas = [dict(zip(COLUNAS, r)) for r in cur]
    for l in linhas:
        l["novo"] = l["primeira_vez"] == agora
    return linhas


def gerar_csv(linhas):
    with open(CSV, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=COLUNAS, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(linhas)


MODELO_HTML = PASTA / "modelo_leads.html"  # molde da página, editável sem mexer no script


def gerar_html(linhas, agora):
    dados = json.dumps(linhas, ensure_ascii=False).replace("</", "<\\/")
    pagina = (MODELO_HTML.read_text(encoding="utf-8")
              .replace("__ATUALIZADO__", agora)
              .replace("__TOTAL__", str(len(linhas)))
              .replace("__DADOS__", dados))
    HTML.write_text(pagina, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="Lead catcher: negócios com poucas avaliações e sem site.")
    ap.add_argument("--cidade", default="Cianorte, PR")
    ap.add_argument("--min-nota", type=float, default=None, help="nota mínima (sem limite se não informado)")
    ap.add_argument("--max-avaliacoes", type=int, default=None, help="máximo de avaliações (sem limite se não informado)")
    args = ap.parse_args()

    chave = carregar_chave()
    agora = datetime.now().strftime("%d/%m/%Y %H:%M")

    encontrados = {}
    for i, categoria in enumerate(CATEGORIAS, 1):
        print(f"[{i}/{len(CATEGORIAS)}] buscando {categoria}...", flush=True)
        for lugar in buscar_termo(categoria, args.cidade, chave):
            if lugar["id"] in encontrados:
                continue
            if qualifica(lugar, args.min_nota, args.max_avaliacoes):
                encontrados[lugar["id"]] = para_linha(lugar, categoria)

    con = abrir_banco()
    with con:
        salvar(con, encontrados.values(), agora)
    linhas = consultar(con, agora)
    con.close()

    gerar_csv(linhas)
    gerar_html(linhas, agora)
    print(f"\n{len(linhas)} leads salvos.")
    print(f"Página: {HTML}")
    print(f"Planilha: {CSV}")


if __name__ == "__main__":
    main()
