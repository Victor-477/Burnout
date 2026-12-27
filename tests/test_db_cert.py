#!/usr/bin/env python3
"""Natives 126-135: SQLite, PKCS#12 certificates and HTTPS with a client
certificate. The certificate half needs `openssl`; without it, it is skipped."""
import base64
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
CRYOC = os.path.join(os.path.dirname(HERE), 'cryoc.py')
FAIL = 0


def check(name, cond, detail=''):
    global FAIL
    FAIL += not cond
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + ('' if cond else f"\n{detail}"))


def cryo(tmp, src, backend='pyro', env=None):
    f = os.path.join(tmp, 'p.cryo')
    with open(f, 'w', encoding='utf-8') as h:
        h.write(src)
    r = subprocess.run([sys.executable, CRYOC, f, '--backend', backend, '--run', '--no-banner',
                        '-o', os.path.join(tmp, 'p.out')], cwd=tmp, text=True,
                       encoding='utf-8', capture_output=True, env={**os.environ, **(env or {})})
    out = r.stdout.split('──\n')[-1] if '── Running' in r.stdout else r.stdout
    return out.strip().splitlines()[-40:], r.stdout + r.stderr


DB = r'''
int b = db_open("t.db");
db_exec(b, "CREATE TABLE t(id INTEGER PRIMARY KEY, nome TEXT)", []);
print(db_exec(b, "INSERT INTO t(nome) VALUES(?),(?)", ["x'); DROP TABLE t; --", "ação"]));
db_exec(b, "BEGIN", []); db_exec(b, "DELETE FROM t", []); db_exec(b, "ROLLBACK", []);
for (map<string,string> l in db_query(b, "SELECT id, nome, NULL AS z FROM t ORDER BY id", [])) {
    print(l["id"] + "|" + l["nome"] + "|" + l["z"] + "|");
}
try { db_exec(b, "INSERT INTO nada VALUES(1)", []); } catch (string e) { print(contains(e, "no such table")); }
db_close(b);
try { db_query(b, "SELECT 1", []); } catch (string e) { print(contains(e, "closed")); }
write_file("lixo.db", repeat("nao sou um banco ", 100));
try { db_open("lixo.db"); print("abriu"); } catch (string e) { print(contains(e, "not a database")); }
b = db_open("t.db"); print(len(db_query(b, "SELECT * FROM t", [])));
'''

CONFINED = r'''
int b = db_open("dentro/t.db");
db_exec(b, "CREATE TABLE t(x)", []);
try { db_exec(b, "ATTACH DATABASE 'fora.db' AS z", []); print("ATTACH escapou"); } catch (string e) { print("attach recusado"); }
try { db_exec(b, "VACUUM INTO 'fora.db'", []); print("VACUUM escapou"); } catch (string e) { print("vacuum recusado"); }
print(len(db_query(b, "SELECT * FROM t", [])));
map<string,string> h = {}; map<string,string> o = {"pfx": "fora.pfx"};
http_start("GET", "http://127.0.0.1:9/", h, "", o);
print("http_start escapou");
'''

CHILD = r'''
try { db_query(1, "SELECT 1", []); print("alcancou o pai"); } catch (string e) { print("isolado"); }
print(db_open(":memory:"));
'''

PARENT = r'''
int b = db_open(":memory:");
print(b);
print(trim(to_string(pyro_run_capture("filho.pyro", [], false)["stdout"])));
print(len(db_query(b, "SELECT 1", [])));
try { db_query(2, "SELECT 1", []); print("alcancou o filho"); } catch (string e) { print("fechado"); }
'''

CERT = r'''
map<string,string> i = pfx_info("c.pfx", "s3nha");
print(i["subject"]);
print(to_number(i["not_after"]) > to_number(i["not_before"]));
write_file("sig.b64", pfx_sign("c.pfx", "s3nha", "sha1", "conteúdo"));
try { pfx_info("c.pfx", "errada"); print("abriu"); } catch (string e) { print("senha recusada"); }
map<string,string> h = {"X-Teste": "sim"};
map<string,string> semcert = {"ca_pem": "ca.pem", "timeout_ms": "4000"};
map<string,string> r = http_request("POST", env("URL"), h, "corpo", semcert);
print(r["status"] + " " + to_string(len(r["error"]) > 0));
map<string,string> com = {"ca_pem": "ca.pem", "pfx": "c.pfx", "pfx_password": "s3nha", "timeout_ms": "4000"};
r = http_request("POST", env("URL"), h, "corpo", com);
print(r["status"] + " " + r["body"] + r["error"]);
int t0 = now_ms();
int bilhete = http_start("POST", env("URL") + "lento", h, "fundo", com);
com["pfx"] = "outro";      // o pedido já copiou as opções
r = http_poll(bilhete);
bool livre = len(keys(r)) == 0 && now_ms() - t0 < 300;
while (len(keys(r)) == 0) { sleep(20); r = http_poll(bilhete); }
print(to_string(livre) + " " + r["body"] + r["error"]);
try { http_poll(bilhete); print("de novo"); } catch (string e) { print("entregue uma vez"); }
map<string,string> semca = {"pfx": "c.pfx", "pfx_password": "s3nha", "timeout_ms": "4000"};
print(http_request("POST", env("URL"), h, "corpo", semca)["status"]);
'''


class Echo(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers['Content-Length'])
        if self.path == '/lento':
            time.sleep(0.5)
        who = dict(x[0] for x in self.connection.getpeercert()['subject'])['commonName']
        body = f"{who}/{self.headers['X-Teste']}/{self.rfile.read(n).decode()}".encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class Quiet(HTTPServer):
    def handle_error(self, *a):     # the refused handshakes are the test
        pass


def main():
    with tempfile.TemporaryDirectory() as tmp:
        got, raw = cryo(tmp, DB)
        check('SQLite: parameters, rollback, NULL, errors, reopen',
              got[-7:] == ['2', "1|x'); DROP TABLE t; --||", '2|ação||', 'true', 'true', 'true', '2'], raw)
        os.mkdir(os.path.join(tmp, 'dentro'))
        got, raw = cryo(tmp, CONFINED, env={'PYRO_POLICY': 'fs.write=dentro;fs.read=dentro;net=*'})
        check('a policy holds inside the SQL and in http_start',
              'attach recusado\nvacuum recusado\n0' in raw and 'http_start() denied' in raw
              and 'escapou' not in raw and not os.path.exists(os.path.join(tmp, 'fora.db')), raw)
        cryo(tmp, CHILD)
        os.replace(os.path.join(tmp, 'p.out'), os.path.join(tmp, 'filho.pyro'))
        got, raw = cryo(tmp, PARENT)
        check('a child program has its own handles', got[-5:] == ['1', 'isolado', '2', '1', 'fechado'], raw)
        for b in ('go', 'node', 'c'):
            _, raw = cryo(tmp, 'print(db_open("x.db"));', b)
            check(f'{b}: refused by name', 'only exist on the Pyro VM' in raw, raw)

        if not shutil.which('openssl'):
            print('  [SKIP] certificates: openssl not found')
            return
        def ossl(*a):
            subprocess.run(['openssl', *a], cwd=tmp, check=True, capture_output=True)
        ossl('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', 'ca.key', '-out', 'ca.pem',
             '-days', '2', '-subj', '/CN=CA de teste')
        for who, cn in (('c', 'EMPRESA TESTE:12345678000195'), ('s', 'localhost')):
            ossl('req', '-newkey', 'rsa:2048', '-nodes', '-keyout', f'{who}.key', '-out', f'{who}.csr', '-subj', f'/CN={cn}')
            with open(os.path.join(tmp, 'ext'), 'w') as f:
                f.write('subjectAltName=DNS:localhost,IP:127.0.0.1\n')
            ossl('x509', '-req', '-in', f'{who}.csr', '-CA', 'ca.pem', '-CAkey', 'ca.key', '-CAcreateserial',
                 '-out', f'{who}.pem', '-days', '2', '-extfile', 'ext')
        ossl('pkcs12', '-export', '-in', 'c.pem', '-inkey', 'c.key', '-certfile', 'ca.pem', '-out', 'c.pfx', '-passout', 'pass:s3nha')
        p = lambda n: os.path.join(tmp, n)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(p('s.pem'), p('s.key'))
        ctx.load_verify_locations(p('ca.pem'))
        ctx.verify_mode = ssl.CERT_REQUIRED
        srv = Quiet(('127.0.0.1', 0), Echo)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        got, raw = cryo(tmp, CERT, env={'URL': f'https://127.0.0.1:{srv.server_port}/', 'NO_PROXY': '127.0.0.1'})
        srv.shutdown()
        check('PKCS#12 and mutual TLS', got[-8:] == [
            'EMPRESA TESTE:12345678000195', 'true', 'senha recusada', '0 true',
            '200 EMPRESA TESTE:12345678000195/sim/corpo',
            'true EMPRESA TESTE:12345678000195/sim/fundo', 'entregue uma vez', '0'], raw)
        with open(p('sig.b64')) as f, open(p('sig'), 'wb') as g:
            g.write(base64.b64decode(f.read()))
        with open(p('dado'), 'w', encoding='utf-8') as f:
            f.write('conteúdo')
        ossl('x509', '-in', 'c.pem', '-pubkey', '-noout', '-out', 'pub.pem')
        r = subprocess.run(['openssl', 'dgst', '-sha1', '-verify', 'pub.pem', '-signature', 'sig', 'dado'],
                           cwd=tmp, capture_output=True, text=True, encoding='utf-8', errors='replace')
        check('openssl verifies the signature', 'Verified OK' in r.stdout, r.stdout + r.stderr)


if __name__ == '__main__':
    main()
    sys.exit(1 if FAIL else 0)
