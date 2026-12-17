import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
import at_http as at


class Tests(unittest.TestCase):
    def test_redirect(self):
        req = at.http.Request(at.LOGIN, data=b"dummy")
        redirect = at.Redirect()
        for code, dest in [(302, at.AT + ".example.org/"), (307, at.URL)]:
            with self.assertRaises(at.Stop):
                redirect.redirect_request(req, None, code, "", {}, dest)
        self.assertIsNone(redirect.redirect_request(req, None, 302, "", {}, at.URL).data)

    def test_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"credentials.json"
            path.write_text('{"nif":"000000000","password":"test"}')
            os.chmod(path, 0o644)
            with self.assertRaises(at.Stop):
                at.credentials(path, False)
            os.chmod(path, 0o600)
            self.assertEqual(at.credentials(path, False)["password"], "test")

    def test_result(self):
        html = '<h1>Inexistência de faturação</h1><input name="mes" value="segredo">'
        self.assertNotIn("segredo", str(at.inspect_result(at.URL, html)))
        with self.assertRaises(at.Stop):
            at.inspect_result(at.AUTH, html)
        with self.assertRaises(at.Stop):
            at.inspect_result(at.URL, "Login")

    @patch("at_http.credentials")
    @patch("at_http.read_page")
    def test_wrong_service(self, read, credentials):
        read.return_value = (at.AUTH+"/jsp/loginRedirectForm.jsp?x",
                             '<script id="data-attributes">{"partID":"outro"}</script>')
        with self.assertRaises(at.Stop):
            at.run("testar", None)
        credentials.assert_not_called()
        self.assertEqual(read.call_count, 1)


class ForwardTests(unittest.TestCase):
    html = """<script>loginSuccess: parseBoolean('true')</script>
        <input name="outside" value="ignore">
        <form id="forwardParticipantForm" method="POST" action="%s">
        <input type="hidden" name="sample" value="a&amp;b">
        </form>""" % at.URL

    @patch("at_http.read_page")
    def test_forward(self, read):
        read.return_value = (at.URL, "<h1>Inexistência de faturação</h1>")
        result = at.finish_login(None, at.LOGIN, self.html)
        self.assertEqual(result["estado"], "pagina_mensal_identificada")
        read.assert_called_once()
        req = read.call_args.args[1]
        self.assertEqual(req.full_url, at.URL)
        self.assertEqual(req.data, b"sample=a%26b")

    @patch("at_http.read_page")
    def test_stop(self, read):
        for html in (self.html.replace("true", "false"),
                     self.html.replace(at.URL, at.AT + "/outra.action"),
                     self.html.replace("hidden", "text"),
                     self.html.replace("sample", "password"),
                     self.html + self.html,
                     self.html + "is2FA: parseBoolean('true')",
                     self.html + "showAlertaModal: parseBoolean('true')"):
            with self.assertRaises(at.Stop):
                at.finish_login(None, at.LOGIN, html)
        read.assert_not_called()


class SubmissionTests(unittest.TestCase):
    html = """
    <input type="checkbox" id="porDeclararCheckbox">Declaro que não emiti, no mês indicado,
    documentos cuja obrigação de comunicação à AT esteja prevista no Decreto-Lei n.º 198/2012,
    de 24 de agosto. &nbsp;
    <form method="post" id="registarTotaisMensais" action="registarTotaisMensais.action">
    <input type="hidden" name="mesAnoTotaisMensais" value=""/>
    <input type="hidden" name="declaracaoContribuinte"/>
    <input type="hidden" name="registarNovo" value="true"/>
    <input type="hidden" name="registo" value=true/>
    <input type="hidden" name="synchronizerToken" value="dummy&amp;123"/>
    </form>
    <form method="post" id="anularTotaisMensais" action="registarTotaisMensais.action">
    <input type="hidden" name="registo" value=false/>
    <input type="hidden" name="synchronizerToken" value="wrong"/>
    </form>"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.month = at.previous_month()
        self.state = self.directory / f"000000000-{self.month}.txt"
        self.posts = []
        self.status = [False, True]
        mock = patch("at_http.read_page", side_effect=self.fake)
        mock.start()
        self.addCleanup(mock.stop)

    def fake(self, client, req):
        import json
        if req.get_method() == "GET":
            self.assertEqual(req.full_url, at.STATUS + "?mesAnoTotaisMensais=" + self.month)
            return req.full_url, json.dumps({"success": True, "existeDeclaracaoRegistada": self.status.pop(0)})
        self.posts.append(req)
        return at.SUBMIT, "sucesso"

    def execute(self, mode="enviar", confirm=True):
        return at.monthly(None, self.html, mode, self.directory, "000000000", confirm)

    def test_preview(self):
        self.assertEqual(self.execute("testar", False)["estado"], "simulacao")
        self.assertFalse(self.posts)
        self.assertFalse(self.state.exists())

    def test_existing(self):
        self.status = [True]
        self.assertEqual(self.execute()["estado"], "ja_declarado")
        self.assertFalse(self.posts)

    def test_send(self):
        from urllib.parse import parse_qs
        self.assertEqual(self.execute()["estado"], "confirmado")
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.posts[0].full_url, at.SUBMIT)
        self.assertEqual(parse_qs(self.posts[0].data.decode()), {
            "declaracaoContribuinte": ["true"], "registo": ["true"], "registarNovo": ["true"],
            "mesAnoTotaisMensais": [self.month], "synchronizerToken": ["dummy&123"]})
        self.assertEqual(self.state.read_text().strip(), "confirmado")

    def test_unknown(self):
        self.status = [False, False, False]
        with self.assertRaisesRegex(at.Stop, "incerto"):
            self.execute()
        with self.assertRaisesRegex(at.Stop, "tentativa"):
            self.execute()
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.state.read_text().strip(), "pendente")

    def test_invalid_status(self):
        self.status = ["false"]
        with self.assertRaises(at.Stop):
            self.execute()
        self.assertFalse(self.posts)

    def test_no_consent(self):
        with self.assertRaises(at.Stop):
            at.run("enviar", None)
        with self.assertRaises(at.Stop):
            self.execute(confirm=False)
        self.assertFalse(self.posts)

    def test_changed_page(self):
        for old in ("Declaro", "registarTotaisMensais.action", "synchronizerToken", "value=true"):
            self.status = [False]
            with self.assertRaises(at.Stop):
                at.monthly(None, self.html.replace(old, "unexpected"), "enviar",
                           self.directory, "000000000", True)
        self.assertFalse(self.posts)

    def test_january(self):
        from datetime import date
        self.assertEqual(at.previous_month(date(2026, 1, 1)), "2025-12")
