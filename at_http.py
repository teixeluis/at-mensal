"""Consulta de histórico e comunicação mensal por inexistência de faturação via HTTPS."""
import argparse
from calendar import monthrange
from datetime import date, datetime, timedelta
from http.client import HTTPException
from zoneinfo import ZoneInfo
import getpass
import json
import os
import re
import ssl
import stat
import sys
import urllib.request as http
from html.parser import HTMLParser
from http.cookiejar import CookieJar
from pathlib import Path
from time import sleep
from urllib.error import HTTPError
from urllib.parse import urlencode, urljoin, urlsplit

AT = "https://faturas.portaldasfinancas.gov.pt"
AUTH = "https://www.acesso.gov.pt"
FORM = "registarTotaisMensaisForm.action"
URL = AT + "/" + FORM
LOGIN = AUTH + "/jsp/submissaoFormularioLogin"


class Stop(Exception):
    pass


def check(condition, reason):
    if not condition:
        raise Stop(reason)


class Redirect(http.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check(urlsplit(newurl).path != "/registarTotaisMensais.action", "Redirecionamento de registo bloqueado.")
        check(newurl.startswith((AT + "/", AUTH + "/")) and "\\" not in newurl,
              "Destino inesperado.")
        check(req.data is None or code in (301, 302, 303), "Reenvio de dados bloqueado.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def read_page(client, request):
    with client.open(request, timeout=20) as response:
        body = response.read(3_000_001)
        check(len(body) <= 3_000_000, "Resposta demasiado grande.")
        return response.url, body.decode(response.headers.get_content_charset() or "utf-8", "replace")


def login_fields(url, html):
    check(url.startswith(AUTH + "/jsp/loginRedirectForm.jsp?"), "Página de login inesperada.")
    def extract(pattern):
        found = re.findall(pattern, html)
        check(len(found) == 1, "O formulário de autenticação mudou.")
        return found[0]

    attrs = json.loads(extract(r'<script[^>]*id="data-attributes"[^>]*>([^<]+)</script>'))
    check(attrs == {"path": FORM, "partID": "EFPF"}, "Serviço inesperado.")
    action = extract(r"urlLogin:\s*stringOrNull\('([^']+)'\)")
    check(urljoin(url, action) == LOGIN and not re.search(r"<base\b", html, re.I),
          "Destino de autenticação inesperado.")
    token = extract(r"_csrf:\s*\{\s*parameterName:\s*`_csrf`,\s*token:\s*\x60([\w-]+)\x60")
    version = extract(r"authVersion:\s*stringOrNull\('(\d+)'\)")
    return dict(attrs, selectedAuthMethod="N", _csrf=token, authVersion=version)


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fields = []
        self.text = []
        self.skip = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip = True
        if tag in ("form", "select", "input", "button"):
            a = dict(attrs)
            name = a.get("name") or a.get("id") or ""
            if not re.fullmatch(r"[a-zA-Z_.\[\]-]{1,60}", name):
                name = ""
            self.fields.append([tag, name])

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = False

    def handle_data(self, data):
        if not self.skip:
            self.text.append(data)


class Forward(HTMLParser):
    """Lê apenas o formulário de passagem da sessão ao e-Fatura."""
    def __init__(self):
        super().__init__()
        self.active = self.found = False
        self.values = []

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if tag == "form":
            check(not self.active, "Formulário intermédio inválido.")
            if data.get("id") == "forwardParticipantForm":
                check(not self.found and data.get("action") == URL
                      and (data.get("method") or "").lower() == "post",
                      "Destino ou método de autenticação inesperado.")
                self.active = self.found = True
        elif self.active and tag in ("input", "select", "textarea", "button"):
            check(tag == "input" and (data.get("type") or "").lower() == "hidden",
                  "A página requer interação.")
            name = data.get("name")
            if name and "disabled" not in data:
                check(name.lower() != "password", "Credenciais inesperadas.")
                self.values.append((name, data.get("value") or ""))

    def handle_endtag(self, tag):
        if tag == "form":
            self.active = False


def finish_login(client, url, html, *, include_html=False):
    if url.startswith(AUTH + "/"):
        def flag(key):
            return bool(re.search(r"\b" + key + r":\s*parseBoolean\('true'\)", html))

        check(not (flag("is2FA") or flag("show2FaModal")), "Segundo fator pendente no portal.")
        check(not (flag("showFiabilizacaoModal") or flag("showAlertaModal")),
              "Aviso ou validação pendente no portal.")
        check(flag("loginSuccess"), "A AT não confirmou o login. Verifica o acesso no portal.")
        form = Forward()
        form.feed(html)
        form.close()
        check(form.found and not form.active and form.values,
              "Login confirmado, mas falta o formulário de passagem ao e-Fatura.")
        request = http.Request(URL, urlencode(form.values).encode(),
                               {"Origin": AUTH, "Referer": AUTH + "/"})
        url, html = read_page(client, request)
        check(url.startswith(AT + "/"), "O e-Fatura não confirmou a sessão recebida.")
    result = inspect_result(url, html)
    return html if include_html else result


def inspect_result(url, html):
    check(urlsplit(url)._replace(query="", fragment="").geturl() == URL,
          "Sessão não confirmada. Verifica no portal se há um passo adicional ou erro de login.")
    page = Page()
    page.feed(html)
    text = " ".join(" ".join(page.text).split())
    check(re.search(r"inexistência de fac?turação", text, re.I),
          "O HTML recebido não identifica o formulário mensal.")
    return {"estado": "pagina_mensal_identificada", "campos_sem_valores": page.fields[:60]}


def credentials(path, create):
    if create:
        nif = input("NIF: ").strip()
        check(sys.stdin.isatty(), "Usa um terminal interativo.")
        password = getpass.getpass("Senha da AT: ")
        check(re.fullmatch("[0-9]{9}", nif) and password, "Dados incompletos.")
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
            json.dump(dict(nif=nif, password=password), f)
        return
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
        info = os.fstat(f.fileno())
        check(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
              and not info.st_mode & 0o077, "Confirma o proprietário e as permissões 600.")
        data = json.load(f)
    check(isinstance(data, dict) and re.fullmatch("[0-9]{9}", str(data.get("nif")))
          and isinstance(data.get("password"), str) and data["password"], "Credenciais inválidas.")
    return {"username": str(data["nif"]), "password": data["password"]}


SUBMIT = AT + "/registarTotaisMensais.action"
STATUS = AT + "/json/obterTotaisMensais.action"
MONTH = "mesAnoTotaisMensais"


def previous_month(today=None):
    today = today or datetime.now(ZoneInfo("Europe/Lisbon")).date()
    return (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")


class Registration(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = self.found = False
        self.fields = {}
        self.checkbox = False
        self.statement = []
        self.collect = False

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if tag == "form":
            check(not self.active, "Formulário sobreposto.")
            if data.get("id") == "registarTotaisMensais":
                check(not self.found and (data.get("method") or "").lower() == "post"
                      and urljoin(URL, data.get("action") or "") == SUBMIT,
                      "Formulário de registo inesperado.")
                self.found = self.active = True
        if tag != "input":
            return
        if data.get("id") == "porDeclararCheckbox":
            check(not self.checkbox and data.get("type") == "checkbox"
                  and "disabled" not in data, "Confirmação indisponível.")
            self.checkbox = self.collect = True
        elif self.active:
            name = data.get("name")
            check(data.get("type") == "hidden" and "disabled" not in data
                  and name and name not in self.fields, "Campo de registo inesperado.")
            self.fields[name] = data.get("value") or ""

    def handle_data(self, text):
        if self.collect and text.strip():
            self.statement.append(" ".join(text.split()))
            self.collect = False

    def handle_endtag(self, tag):
        if tag == "form":
            self.active = False

    def validate(self):
        check(self.found and not self.active and self.checkbox and self.statement == [
            "Declaro que não emiti, no mês indicado, documentos cuja obrigação de comunicação à AT "
            "esteja prevista no Decreto-Lei n.º 198/2012, de 24 de agosto."],
            "A declaração de confirmação mudou. Verifica o portal.")
        fields = self.fields
        check(set(fields) == {MONTH, "declaracaoContribuinte", "registo", "registarNovo",
                              "synchronizerToken"}, "Os campos do formulário mudaram.")
        check(fields["registo"] in ("true", "true/") and fields["registarNovo"] == "true"
              and not fields[MONTH] and not fields["declaracaoContribuinte"]
              and fields["synchronizerToken"].strip(), "Estado inicial de registo inesperado.")
        return fields["synchronizerToken"]


HISTORY = AT + "/consultarComunicacaoInexistenciaFaturacao.action"
HISTORY_JSON = AT + "/json/obterComunicacaoInexistenciaFaturacao.action"


class YearFilter(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.years = set()

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if tag == "select":
            self.active = data.get("id") == "anoFilter"
        elif tag == "option" and self.active and "disabled" not in data:
            year = data.get("value") or ""
            if re.fullmatch(r"[0-9]{4}", year):
                self.years.add(year)

    def handle_endtag(self, tag):
        if tag == "select":
            self.active = False


def history_year(client, year):
    target = HISTORY_JSON + "?" + urlencode({"anoFilter": year, "mesFilter": ""})
    req = http.Request(target, headers={"Accept": "application/json", "Referer": HISTORY,
        "X-Requested-With": "XMLHttpRequest", "Cache-Control": "no-cache"})
    url, body = read_page(client, req)
    check(url == target, "Redirecionamento inesperado na consulta do histórico.")
    data = json.loads(body)
    check(isinstance(data, dict) and data.get("success") is True and not data.get("errors"),
          f"A AT não confirmou a consulta de {year}.")
    rows = data.get("linhas")
    total = data.get("totalElementos")
    if rows is None and total == 0:
        rows = []
    check(isinstance(rows, list) and type(total) is int and len(rows) == total,
          f"Histórico incompleto para {year}.")
    for row in rows:
        check(isinstance(row, dict) and all(key in row for key in
              ("mesAno", "dComunicacao", "dEstado", "estado"))
              and re.fullmatch(year + r"/(0[1-9]|1[0-2])", str(row["mesAno"]))
              and isinstance(row["estado"], str) and row["estado"].strip()
              and all(row[k] is None or isinstance(row[k], str) for k in ("dComunicacao", "dEstado")),
              f"Linha de histórico inesperada em {year}.")
        yield {"ano_mes_comunicacao": row["mesAno"], "data_comunicacao": row["dComunicacao"],
               "data_situacao": row["dEstado"], "situacao": row["estado"]}


def history(client, period=None):
    url, html = read_page(client, HISTORY)
    check(url == HISTORY, "A sessão não chegou ao histórico.")
    page = YearFilter()
    page.feed(html)
    page.close()
    check(page.years, "O portal não apresentou os anos disponíveis.")
    years = sorted(page.years, reverse=True)
    if period:
        check(period[:4] in page.years, "Ano indisponível no portal.")
        years = [period[:4]]
    rows = [row for year in years for row in history_year(client, year)]
    if period and len(period) == 7:
        rows = [r for r in rows if r["ano_mes_comunicacao"] == period.replace("-", "/")]
    rows.sort(key=lambda r: (r["ano_mes_comunicacao"], r["data_situacao"] or "",
                             r["data_comunicacao"] or ""), reverse=True)
    return {"estado": "historico", "total": len(rows), "comunicacoes": rows}


def registered(client, period):
    target = STATUS + "?" + urlencode({MONTH: period})
    req = http.Request(target, headers={"Accept": "application/json", "Referer": URL,
        "X-Requested-With": "XMLHttpRequest", "Cache-Control": "no-cache"})
    url, body = read_page(client, req)
    check(url == target, "Redirecionamento na consulta mensal.")
    data = json.loads(body)
    check(isinstance(data, dict) and data.get("success") is True
          and isinstance(data.get("existeDeclaracaoRegistada"), bool)
          and data.get(MONTH, period) == period and not data.get("errors"),
          "A AT não confirmou o estado do mês.")
    return data["existeDeclaracaoRegistada"]


DOCUMENTS = AT + "/consultarDocumentosEmitente.action"
DOCUMENTS_JSON = AT + "/json/obterDocumentosEmitente.action"
CLASSES = {"SI": "faturas", "WD": "documentos de conferência", "PY": "recibos"}


class Blocked(Stop):
    def __init__(self, period, code, message):
        super().__init__(message)
        self.result = {"mes": period, "estado": code, "envio_tentado": False, "erro": message}


def interval(start, end):
    try:
        if not all(isinstance(s, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", s)
                   for s in (start, end)):
            raise ValueError
        first, last = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError:
        raise Stop("Usa faturas --inicio AAAA-MM-DD --fim AAAA-MM-DD com datas válidas.") from None
    check(first <= last, "A data inicial tem de ser anterior ou igual à final.")
    return first, last


def documents(client, first, last, kind):
    params = {"numDocumentoFilter": "", "nifAdquirenteFilter": "", "classeDocumentoFilter": kind,
              "dataInicioFilter": first.isoformat(), "dataFimFilter": last.isoformat(),
              "semRecibosVerdesFilter": "N"}
    target = DOCUMENTS_JSON + "?" + urlencode(params)
    req = http.Request(target, headers={"Accept": "application/json", "Referer": DOCUMENTS,
        "X-Requested-With": "XMLHttpRequest", "Cache-Control": "no-cache"})
    url, body = read_page(client, req)
    check(url == target, "Redirecionamento inesperado na consulta de documentos.")
    data = json.loads(body)
    check(isinstance(data, dict) and data.get("success") is True and not data.get("errors"),
          f"A AT não confirmou a consulta de {CLASSES[kind]}.")
    messages = data.get("messages", {})
    check(isinstance(messages, dict) and not messages.get("error") and not messages.get("warning"),
          f"A AT devolveu um aviso na consulta de {CLASSES[kind]}.")
    rows = data.get("linhas")
    check(isinstance(rows, list) and all(type(data.get(k)) is int and data[k] == len(rows)
          for k in ("numElementos", "totalElementos")),
          f"Consulta de {CLASSES[kind]} incompleta. Reduz o intervalo e verifica o portal.")
    for row in rows:
        try:
            issued = date.fromisoformat(row["dataEmissaoDocumento"][:10])
        except (KeyError, TypeError, ValueError):
            raise Stop("A AT devolveu um documento sem data válida.") from None
        check(first <= issued <= last, "A AT devolveu um documento fora do intervalo.")
    return rows, data.get("dataProcessamento")


def invoices(client, first, last):
    rows, processed = documents(client, first, last, "SI")
    result = []
    for row in rows:
        check(row.get("numerodocumento"), "Fatura sem número na resposta da AT.")
        result.append({
            "numero": row["numerodocumento"], "atcud": row.get("atcud"),
            "nif_adquirente": row.get("nifAdquirenteInternac") or row.get("nifAdquirente"),
            "nome_adquirente": row.get("nomeAdquirente"),
            "data_emissao": row["dataEmissaoDocumento"], "tipo": row.get("tipoDocumentoDesc"),
            "total": row.get("valorTotal"), "iva": row.get("valorTotalIva"),
            "base_tributavel": row.get("valorTotalBaseTributavel"),
            "situacao": row.get("estadoBeneficioDescEmitente")})
    return {"estado": "faturas", "inicio": first.isoformat(), "fim": last.isoformat(),
            "data_processamento": processed, "total": len(result), "faturas": result}


def ensure_no_documents(client, period):
    first = date.fromisoformat(period + "-01")
    last = first.replace(day=monthrange(first.year, first.month)[1])
    for index, (kind, label) in enumerate(CLASSES.items()):
        if index:
            # Espaçar consultas consecutivas. Nunca repetir um pedido recusado.
            sleep(6)
        try:
            rows, processed = documents(client, first, last, kind)
            if not rows:
                check(isinstance(processed, str) and date.fromisoformat(processed[:10]) > last,
                      "Dados da AT sem processamento posterior ao fim do mês.")
        except (Stop, ValueError, OSError, HTTPException) as exc:
            detail = str(exc) if isinstance(exc, Stop) else type(exc).__name__
            if isinstance(exc, HTTPError):
                detail = f"HTTP {exc.code}"
            raise Blocked(period, "consulta_inconclusiva",
                          f"Consulta de {label} inconclusiva para {period}. {detail}") from exc
        if rows:
            code = "faturas_emitidas" if kind == "SI" else "documentos_emitidos"
            raise Blocked(period, code, f"A AT indica {label} em {period}. Total de registos: {len(rows)}.")


def monthly(client, html, mode, state_dir, nif, confirm):
    period = previous_month()
    result = {"mes": period, "envio_tentado": False}
    try:
        existing = registered(client, period)
    except (Stop, ValueError, OSError, HTTPException) as exc:
        raise Blocked(period, "consulta_inconclusiva",
                      f"Não foi possível verificar a comunicação de {period} na AT.") from exc
    if existing:
        if mode == "enviar":
            raise Blocked(period, "ja_declarado", f"A comunicação de {period} já está registada na AT.")
        return dict(result, estado="ja_declarado")
    form = Registration()
    form.feed(html)
    form.close()
    token = form.validate()
    state = state_dir / f"{nif}-{period}.txt"
    check(not state.exists(), "Já houve uma tentativa para este mês. Confirma no portal.")
    ensure_no_documents(client, period)
    if mode == "testar":
        return dict(result, estado="simulacao", declaracao=form.statement[0])
    check(mode == "enviar" and confirm is True, "Falta confirmar a declaração.")
    fields = {MONTH: period, "declaracaoContribuinte": "true", "registarNovo": "true",
              "registo": "true", "synchronizerToken": token}
    req = http.Request(SUBMIT, urlencode(fields).encode(), {"Origin": AT, "Referer": URL})
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        fd = os.open(state, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600)
    except FileExistsError:
        raise Stop("Outro processo já reservou este mês.") from None
    with os.fdopen(fd, "w") as f:
        f.write("pendente\n")
        f.flush()
        os.fsync(f.fileno())
    try:
        read_page(client, req)
        if registered(client, period):
            state.write_text("confirmado\n")
            return dict(result, estado="confirmado", envio_tentado=True)
    except Exception:
        pass
    raise Stop(f"Envio tentado para {period}, resultado incerto. Consulta o portal antes de repetir.")


def run(mode, path, confirm=False, state_dir=None, *, period=None, start=None, end=None):
    if mode == "faturas":
        first, last = interval(start, end)
    else:
        check(start is None and end is None, "--inicio e --fim só são válidos com faturas.")
    if period is not None:
        check(mode == "consultar" and re.fullmatch(r"[0-9]{4}(-(?:0[1-9]|1[0-2]))?", period),
              "Usa consultar --ano AAAA ou consultar --mes AAAA-MM.")
    check((mode == "enviar" and confirm is True)
          or (mode in ("publico", "testar", "configurar", "consultar", "faturas") and not confirm),
          "Para enviar, usa enviar --confirmo-nao-emissao apenas se a declaração for verdadeira.")
    if mode == "configurar":
        credentials(path, True)
        return {"estado": "ficheiro_criado"}
    jar = CookieJar()
    ctx = ssl.create_default_context()
    # Algumas distribuições de Python não localizam o ficheiro de certificados do sistema.
    bundle = Path("/etc/ssl/cert.pem")
    if (not ctx.get_ca_certs() and not ssl.get_default_verify_paths().capath
            and "SSL_CERT_FILE" not in os.environ and "SSL_CERT_DIR" not in os.environ
            and bundle.is_file()):
        ctx.load_verify_locations(cafile=str(bundle))
    client = http.build_opener(Redirect(), http.HTTPCookieProcessor(jar),
                               http.HTTPSHandler(context=ctx))
    url, html = read_page(client, URL)
    fields = login_fields(url, html)
    if mode == "publico":
        return {"estado": "formulario_login_identificado", "cookies": len(jar)}
    fields.update(credentials(path, False))
    req = http.Request(LOGIN, urlencode(fields).encode(), {"Origin": AUTH, "Referer": url})
    html = finish_login(client, *read_page(client, req), include_html=True)
    if mode == "faturas":
        return invoices(client, first, last)
    if mode == "consultar":
        return history(client, period)
    return monthly(client, html, mode, state_dir or path.parent / "data", fields["username"], confirm)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("modo", choices=["configurar", "publico", "consultar", "faturas", "testar", "enviar"],
                        help="configurar guarda as credenciais, publico verifica o acesso, "
                             "consultar lista o histórico, faturas lista as faturas emitidas, testar simula e enviar submete com confirmação explícita.")
    parser.add_argument("--confirmo-nao-emissao", action="store_true",
                        help="Declaro que não emiti documentos sujeitos a comunicação no mês anterior.")
    parser.add_argument("--dados", type=Path, help="Diretório persistente para evitar reenvios.")
    parser.add_argument("--ficheiro", type=Path, default=Path(__file__).with_name("credentials.json"),
                        help="Ficheiro de credenciais (por omissão, credentials.json junto ao script).")
    filters = parser.add_mutually_exclusive_group()
    filters.add_argument("--ano", metavar="AAAA", help="Consultar um ano de faturação.")
    filters.add_argument("--mes", metavar="AAAA-MM", help="Consultar um mês de faturação.")
    parser.add_argument("--inicio", metavar="AAAA-MM-DD", help="Primeiro dia de emissão, inclusive.")
    parser.add_argument("--fim", metavar="AAAA-MM-DD", help="Último dia de emissão, inclusive.")
    args = parser.parse_args()
    period = args.mes if args.mes is not None else args.ano
    if period is not None and (args.modo != "consultar" or len(period) != (7 if args.mes is not None else 4)):
        parser.error("Usa consultar --ano AAAA ou consultar --mes AAAA-MM.")
    try:
        result = run(args.modo, args.ficheiro, args.confirmo_nao_emissao, args.dados,
                     period=period, start=args.inicio, end=args.fim)
        print(json.dumps(result, ensure_ascii=False))
    except Blocked as error:
        print(json.dumps(error.result, ensure_ascii=False))
        sys.exit(1)
    except Exception as error:
        reason = str(error) if isinstance(error, Stop) else type(error).__name__
        if isinstance(error, HTTPError):
            reason = f"HTTP {error.code}"
        print(json.dumps({"erro": reason}, ensure_ascii=False))
        sys.exit(1)
