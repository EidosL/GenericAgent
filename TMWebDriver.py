import json, threading, time, uuid, queue, socket, requests, traceback
from typing import Any
from simple_websocket_server import WebSocketServer, WebSocket
import bottle
from bottle import request

def safe_print(*a, **k):
    try: print(*a, **k)
    except: pass

class Session:
    def __init__(self, session_id, info, client=None):
        self.id = session_id
        self.info = info
        self.connect_at = time.time()
        self.disconnect_at = None
        self.type = info.get('type', 'ws')
        self.ws_client = client if self.type in ('ws', 'ext_ws') else None
        self.http_queue = client if self.type == 'http' else None
    @property
    def url(self): return self.info.get('url', '')
    def is_active(self):
        if self.type == 'http' and time.time() - self.connect_at > 60: self.mark_disconnected()
        return self.disconnect_at is None
    def reconnect(self, client, info):
        self.info = info
        self.type = info.get('type', 'ws')
        if self.type in ('ws', 'ext_ws'):
            self.ws_client = client
            self.http_queue = None
        elif self.type == 'http':
            self.http_queue = client
        self.connect_at = time.time()
        self.disconnect_at = None
    def mark_disconnected(self):
        if self.disconnect_at is None: safe_print(f"Tab disconnected: {self.url} (Session: {self.id})")
        self.disconnect_at = time.time()


class TMWebDriver:  
    def __init__(self, host: str = '127.0.0.1', port: int = 18765):  
        self.host, self.port = host, port
        self.sessions, self.results, self.acks = {}, {}, {}
        self.exec_events = {}  # exec_id -> Event: 结果写入唤醒(execute_js等待环), 见_put_result
        self.exp_tokens = {}  # exp_*受限接口: token -> {'ws_client':固定连接,'tabs':{本组tabId:URL}}
        self.default_session_id = None  
        self.latest_session_id = None  
        self.is_remote = socket.socket().connect_ex((host, port+1)) == 0
        if not self.is_remote:  
            self.start_ws_server()  
            self.start_http_server()
        else:
            self.remote = f'http://{self.host}:{self.port+1}/link'

    def start_http_server(self):
        self.app = app = bottle.Bottle()
        @app.hook('before_request')
        def reject_web_origin(): request.headers.get('Origin') is not None and bottle.abort(403)

        @app.route('/api/longpoll', method=['GET', 'POST'])
        def long_poll():
            data = request.json
            session_id = data.get('sessionId')  
            session_info = {'url': data.get('url'), 'title': data.get('title', ''), 'type': 'http'}  
            if session_id not in self.sessions: 
                session = Session(session_id, session_info, queue.Queue())
                safe_print(f"Browser http connected: {session.url} (Session: {session_id})")  
                self.sessions[session_id] = session
            session = self.sessions[session_id]
            if session.disconnect_at is not None and session.type != 'http': session.reconnect(queue.Queue(), session_info)
            session.disconnect_at = None
            if session.type == 'http': msgQ = session.http_queue
            else: return json.dumps({"id": "", "ret": "use ws"})
            session.connect_at = start_time = time.time()
            while time.time() - start_time < 5:
                try:
                    msg = msgQ.get(timeout=0.2)
                    try: self.acks[json.loads(msg).get('id','')] = True
                    except Exception: traceback.print_exc()
                    return msg
                except queue.Empty: continue
            return json.dumps({"id": "", "ret": "next long-poll"})

        @app.route('/api/result', method=['GET','POST'])
        def result():
            data = request.json
            if data.get('type') == 'result':  
                self._put_result(data.get('id'), {'success': True, 'data': data.get('result'), 'newTabs': data.get('newTabs', [])})
            elif data.get('type') == 'error':  
                self._put_result(data.get('id'), {'success': False, 'data': data.get('error'), 'newTabs': data.get('newTabs', [])})
            return 'ok'

        @app.route('/link', method=['GET','POST'])
        def link():
            data = request.json
            if data.get('cmd') == 'get_all_sessions': return json.dumps({'r': self.get_all_sessions()}, ensure_ascii=False)  
            if data.get('cmd') == 'find_session': 
                url_pattern = data.get('url_pattern', '')
                return json.dumps({'r': self.find_session(url_pattern)}, ensure_ascii=False)
            if data.get('cmd') == 'execute_js':
                session_id = data.get('sessionId')
                code = data.get('code')
                timeout = float(data.get('timeout', 10.0))
                try: result = self.execute_js(code, timeout=timeout, session_id=session_id,
                                              allow_fallback=bool(data.get('allowFallback', True)),
                                              skip_new_tab_grace=bool(data.get('skipNewTabGrace', False)))
                except Exception as e:
                    # M1: keep structured error payloads (dict) intact across the remote bridge
                    _err = e.args[0] if e.args and isinstance(e.args[0], dict) else str(e)
                    return json.dumps({'r': {'error': _err}}, ensure_ascii=False)
                try: safe_print('[remote result]', (str(code)[:50] + ' RESULT:' +str(result)[:50]).replace('\n', ' '))
                except Exception: pass
                return json.dumps({'r': result}, ensure_ascii=False)
            if isinstance(data.get('cmd'), str) and data['cmd'].startswith('exp_'):
                # 调用方鉴权缺口：现有条件无法可靠建立双方信任（环境变量可继承可伪造，
                # loopback/Origin不证明身份），exp_*无条件拒绝，不受任何环境开关影响。
                # 最小缺口 = 带外预共享秘密 + 逐请求签名验证（未实现）。
                bottle.abort(404)
                try: return json.dumps({'r': self._exp_handle(data)}, ensure_ascii=False)
                except Exception as e: return json.dumps({'r': {'ok': False, 'error': 'exp: %s' % e}}, ensure_ascii=False)
            return 'ok'
        def run():
            from wsgiref.simple_server import make_server, WSGIServer, WSGIRequestHandler
            from socketserver import ThreadingMixIn
            class _T(ThreadingMixIn, WSGIServer): pass
            class _H(WSGIRequestHandler):
                def log_request(self, *a): pass
            make_server(self.host, self.port+1, app, server_class=_T, handler_class=_H).serve_forever()
        http_thread = threading.Thread(target=run, daemon=True)
        http_thread.start()  

    def _put_result(self, exec_id, value):
        # 结果写入统一入口: 写 results 后立即 set 事件唤醒 execute_js 等待环(替代固定sleep轮询)
        self.results[exec_id] = value
        ev = self.exec_events.pop(exec_id, None)
        if ev is not None: ev.set()

    def clean_sessions(self):
        sids = list(self.sessions.keys())
        for sid in sids:
            session = self.sessions[sid]
            if not session.is_active() and time.time() - session.disconnect_at > 600:
                del self.sessions[sid]
    
    def start_ws_server(self) -> None:  
        driver = self  
        class JSExecutor(WebSocket):  
            def handle(self) -> None:  
                try:  
                    data = json.loads(self.data)  
                    if data.get('type') == 'ready':  
                        session_id = data.get('sessionId')  
                        session_info = {'url': data.get('url'), 'title': data.get('title', ''),
                            'connected_at': time.time(), 'type': 'ws'}  
                        driver._register_client(session_id, self, session_info)  
                    elif data.get('type') in ['ext_ready', 'tabs_update']:
                        tabs = data.get('tabs', [])
                        current_tab_ids = {str(tab['id']) for tab in tabs}
                        safe_print(f"Received tabs update: {current_tab_ids}")
                        for sid in list(driver.sessions.keys()):
                            sess = driver.sessions[sid]
                            if sess.type == 'ext_ws' and sid not in current_tab_ids:
                                sess.mark_disconnected()
                        for tab in tabs:
                            session_id = str(tab['id'])
                            session_info = {'url': tab.get('url'), 'title': tab.get('title', ''), 'connected_at': time.time(), 'type': 'ext_ws'}
                            sess = driver.sessions.get(session_id)
                            if sess and sess.is_active(): sess.info = session_info
                            else: driver._register_client(session_id, self, session_info)
                    elif data.get('type') == 'ack': driver.acks[data.get('id','')] = True
                    elif data.get('type') == 'result':  
                        driver._put_result(data.get('id'), {'success': True, 'data': data.get('result'), 'newTabs': data.get('newTabs', [])})
                    elif data.get('type') == 'error':  
                        driver._put_result(data.get('id'), {'success': False, 'data': data.get('error'), 'newTabs': data.get('newTabs', [])})
                except Exception as e:  
                    safe_print(f"Error handling message: {e}")  
                    if hasattr(self, 'data'): safe_print(self.data)  
            def connected(self): (f"New connection from {self.address}")  
            def handle_close(self): 
                safe_print(f"WS Connection closed: {self.address}")
                driver._unregister_client(self)  
        
        self.server = WebSocketServer(self.host, self.port, JSExecutor, select_interval=0.005)  
        server_thread = threading.Thread(target=self.server.serve_forever)  
        server_thread.daemon = True  
        server_thread.start()  
        safe_print(f"WebSocket server running on ws://{self.host}:{self.port}")  
    
    def _register_client(self, session_id: str, client: WebSocket, session_info) -> None:  
        is_new_session = session_id not in self.sessions

        if is_new_session:
            session = Session(session_id, session_info, client)
            self.sessions[session_id] = session            
            safe_print(f"New tab connected: {session.url} (Session: {session_id})")  
        else:
            session = self.sessions[session_id]
            session.reconnect(client, session_info)
            safe_print(f"Tab reconnected: {session.url} (Session: {session_id})")  

        self.latest_session_id = session_id
        if self.default_session_id is None: self.default_session_id = session_id 
    
    def _unregister_client(self, client: WebSocket) -> None:  
        for session in self.sessions.values():
            if session.ws_client == client: session.mark_disconnected()
    
    def execute_js(self, code, timeout=15, session_id=None, allow_fallback=True, skip_new_tab_grace=False) -> Any:  
        if session_id is None:
            if not allow_fallback:
                raise ValueError("allow_fallback=False 时必须显式提供 session_id（禁止使用 default_session_id 回退）")
            session_id = str(self.default_session_id)
        else:
            session_id = str(session_id)
        if self.is_remote:
            safe_print('remote_execute_js')
            cmd = {"cmd": "execute_js", "sessionId": session_id, "code": code, "timeout": str(timeout)}
            if not allow_fallback: cmd["allowFallback"] = False
            if skip_new_tab_grace: cmd["skipNewTabGrace"] = True
            response = self._remote_cmd(cmd).get('r', {})
            if response.get('error') is not None: raise Exception(response['error'])
            return response
 
        session = self.sessions.get(session_id)
        if not session or not session.is_active(): 
            time.sleep(3)
            session = self.sessions.get(session_id)
            if not session or not session.is_active(): 
                if not allow_fallback:
                    raise ValueError(f"会话ID {session_id} 未连接（禁止回退到其他会话）")
                alive_sessions = [s for s in self.sessions.values() if s.is_active()]
                if alive_sessions:
                    session = alive_sessions[0]  
                    safe_print(f"会话 {session_id} 未连接，自动切换到最新活动会话: {session.id}")
                    session_id = self.default_session_id = session.id
                if not session or not session.is_active(): 
                    raise ValueError(f"会话ID {session_id} 未连接")  
        if not allow_fallback and getattr(session, 'type', None) != 'ext_ws':
            raise ValueError(f"会话ID {session_id} 不是 ext_ws 扩展桥会话（禁止回退）")

        tp = session.type
        if tp not in ('ws', 'http', 'ext_ws'):
            raise ValueError(f"Unsupported session type: {tp}")
        exec_id = str(uuid.uuid4())  
        _ev = threading.Event(); self.exec_events[exec_id] = _ev
        payload_dict = {'id': exec_id, 'code': code}
        if tp == 'ext_ws': payload_dict['tabId'] = int(session.id)
        if skip_new_tab_grace: payload_dict['skipNewTabGrace'] = True
        payload = json.dumps(payload_dict)

        if tp in ['ws', 'ext_ws']: session.ws_client.send_message(payload)  
        elif tp == 'http': session.http_queue.put(payload)

        start_time = time.time()  
        self.clean_sessions() 
        hasjump = acked = False

        while exec_id not in self.results:  
            _ev.wait(0.01)  # 事件唤醒: _put_result 写入结果即set; 0.01s上限仅为活性/超时/jump检查兜底
            if not acked and exec_id in self.acks:
                acked = True; start_time = time.time()
            if tp in ['ws', 'ext_ws']:
                if not session.is_active(): hasjump = True
                if hasjump and session.is_active():
                    self.exec_events.pop(exec_id, None)
                    return {'result': f"Session {session_id} reloaded.", "closed":1}
            if time.time() - start_time > timeout:  
                self.exec_events.pop(exec_id, None)  # 超时/重载早退清理事件, 防泄漏
                if tp in ['ws', 'ext_ws']:
                    if hasjump: return {'result': f"Session {session_id} reloaded and new page is loading...", 'closed':1}
                    if acked: return {"result": f"No response data in {timeout}s (ACK received, script may still be running)"}
                    return {"result": f"No response data in {timeout}s (no ACK, script may not have been delivered)"}
                elif tp == 'http':
                    if acked: return {"result": f"Session {session_id} no response in {timeout}s (delivered but no result)"}
                    return {"result": f"Session {session_id} no response in {timeout}s (script not polled)"}
        
        result = self.results.pop(exec_id)  
        if exec_id in self.acks: self.acks.pop(exec_id)
        if not result['success']: raise Exception(result['data'])  
        rr = {'data': result['data']}
        newtabs = result.get('newTabs', []); [x.pop('ts', None) for x in newtabs]
        if newtabs: rr['newTabs'] = newtabs
        return rr
    
    def _remote_cmd(self, cmd):
        try: return requests.post(self.remote, headers={"Content-Type": "application/json"}, json=cmd, timeout=30).json()
        except (ConnectionError, requests.exceptions.ConnectionError):
            raise ConnectionError("TMWebDriver master未运行，看tmwebdriver_sop后台启动一个TMWebDriver")

    # ===== exp_*: 受限实验标签生命周期(gold_scoped_ab专用) =====
    # 信任面: 无法可靠鉴别受信实验客户端(环境变量可继承/loopback不证明身份)，
    # 故 /link 的 exp_* 无条件拒绝(404)，不受环境开关影响；能力面代码保留待鉴权通道落地。
    # 能力面: 白名单站点创建 / 内部ref定位(不接受外部tabId) / CDP方法固定, 钉死桥连接, 漂移即拒。
    EXP_SITES = {'chatgpt': 'https://chatgpt.com/', 'gemini': 'https://gemini.google.com/app'}
    def _exp_bridge_client(self):
        clients = {id(s.ws_client): s.ws_client for s in self.sessions.values()
                   if s.type == 'ext_ws' and s.is_active() and s.ws_client is not None}
        if len(clients) != 1:
            raise RuntimeError('扩展桥连接缺失或不唯一，拒绝exp绑定')
        return list(clients.values())[0]

    def _exp_wait(self, ws_client, envelope, timeout=10.0):
        exec_id = str(uuid.uuid4())
        ws_client.send_message(json.dumps({'id': exec_id, 'code': envelope}))
        start = time.time()
        while exec_id not in self.results:
            time.sleep(0.1)
            if time.time() - start > timeout:
                raise RuntimeError('bridge no response in %.0fs, result uncertain' % timeout)
        res = self.results.pop(exec_id)
        self.acks.pop(exec_id, None)
        return res  # {'success': bool, 'data': ...}；失败时data=桥错误原文

    def _exp_handle(self, data):
        cmd, token = data.get('cmd'), data.get('token')
        if cmd == 'exp_bind':
            ws_client = self._exp_bridge_client()
            token = str(uuid.uuid4())
            self.exp_tokens[token] = {'ws_client': ws_client, 'tabs': {}, 'nrefs': 0}
            return {'ok': True, 'token': token}
        rec = self.exp_tokens.get(token)
        if rec is None: return {'ok': False, 'error': 'exp: invalid or expired token'}
        if not any(s.type == 'ext_ws' and s.is_active() and s.ws_client is rec['ws_client']
                   for s in self.sessions.values()):
            del self.exp_tokens[token]
            return {'ok': False, 'error': 'exp: bridge connection drifted; refuse to continue'}
        if cmd == 'exp_new_tab':
            site = data.get('site')
            if site not in self.EXP_SITES: return {'ok': False, 'error': 'exp: site not allowed'}
            res = self._exp_wait(rec['ws_client'], {'cmd': 'tabs', 'method': 'create',
                                                    'url': self.EXP_SITES[site], 'active': False},
                                 timeout=float(data.get('timeout', 20)))
            if not res['success']: return {'ok': False, 'error': str(res['data'])}
            info = res['data'] if isinstance(res['data'], dict) else {}
            tab_id = info.get('id')
            if not isinstance(tab_id, int) or isinstance(tab_id, bool):
                return {'ok': False, 'error': 'exp: create receipt malformed', 'raw': str(info)[:200]}
            rec['nrefs'] += 1
            ref = rec['nrefs']
            rec['tabs'][ref] = (tab_id, self.EXP_SITES[site])
            return {'ok': True, 'ref': ref, 'url': info.get('url'), 'title': info.get('title')}
        ref = data.get('ref')
        if not isinstance(ref, int) or isinstance(ref, bool) or ref not in rec['tabs']:
            return {'ok': False, 'error': 'exp: ref not issued by this token; no external tabId accepted'}
        tab_id, owned_url = rec['tabs'][ref]
        timeout = float(data.get('timeout', 10))
        verify_env = {'cmd': 'cdp', 'tabId': tab_id, 'method': 'Runtime.evaluate',
                      'params': {'expression': 'location.href', 'returnByValue': True}}
        if cmd == 'exp_verify':
            res = self._exp_wait(rec['ws_client'], verify_env, timeout)
            if not res['success']: return {'ok': False, 'error': str(res['data'])}
            try: href = res['data']['result']['value']
            except (KeyError, TypeError):
                return {'ok': False, 'error': 'exp: href unreadable', 'raw': str(res['data'])[:200]}
            return {'ok': True, 'href': href,
                    'allowed': isinstance(href, str) and href == owned_url}
        if cmd == 'exp_close':
            res = self._exp_wait(rec['ws_client'], {'cmd': 'cdp', 'tabId': tab_id,
                                                    'method': 'Page.close'}, timeout)
            if not res['success']:
                return {'ok': False, 'closed': False, 'error': str(res['data'])}
            try:
                probe = self._exp_wait(rec['ws_client'], verify_env, timeout)
            except Exception as e:
                return {'ok': False, 'closed': False, 'verified_gone': False,
                        'error': 'exp: disappearance probe uncertain (断连/超时不接受为证明), 阻止下一组: %s' % e}
            ev = str(probe['data']).strip()
            if (not probe['success']) and ev.lower() == 'no tab with id: %d' % tab_id:
                del rec['tabs'][ref]
                return {'ok': True, 'closed': True, 'verified_gone': True, 'evidence': ev}
            return {'ok': False, 'closed': False, 'verified_gone': False,
                    'error': 'exp: exact absence unconfirmed (不接受子串匹配), 阻止下一组',
                    'probe': ev[:300]}
        if cmd == 'exp_release':
            del self.exp_tokens[token]
            return {'ok': True}
        return {'ok': False, 'error': 'exp: unknown cmd'}

    def get_all_sessions(self):  
        if self.is_remote:
            return self._remote_cmd({"cmd": "get_all_sessions"}).get('r', [])
        return [{'id': session.id, **session.info} for session in self.sessions.values()
                if session.is_active()]  

    def get_session_dict(self):
        return {session['id']: session['url'] for session in self.get_all_sessions()}
        
    def find_session(self, url_pattern: str):
        if url_pattern == '': 
            session = self.sessions.get(self.latest_session_id)
            return [(session.id, session.info)] if session else []
        matching_sessions = []  
        for session in self.sessions.values():
            if not session.is_active(): continue
            if 'url' in session.info and url_pattern in session.info['url']:  
                matching_sessions.append((session.id, session.info))  
        return matching_sessions

    def set_session(self, url_pattern: str) -> bool:  
        if self.is_remote:
            matched = self._remote_cmd({"cmd": "find_session", "url_pattern": url_pattern}).get('r', [])
        else:
            matched = self.find_session(url_pattern)
        if not matched: return safe_print(f"警告: 未找到URL包含 '{url_pattern}' 的会话")  
        if len(matched) > 1: safe_print(f"警告: 找到多个URL包含 '{url_pattern}' 的会话，选择第一个")  
        self.default_session_id, info = matched[0]
        safe_print(f"成功设置默认会话: {self.default_session_id}: {info['url']}")  
        return self.default_session_id  
    
    def jump(self, url, timeout=10): self.execute_js(f"window.location.href='{url}'", timeout=timeout)
    
if __name__ == "__main__":
    driver = TMWebDriver(host='127.0.0.1', port=18765)