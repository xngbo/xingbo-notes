#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
higress_console.py — Higress Console API 命令行封装（随 skill api-doc-to-higress-mcp 发布）

仅依赖 Python ≥ 3.7 标准库（argparse/json/urllib/os/sys/getpass 等），Windows/Mac/Linux 通用。
端点定义以官方 Console API 文档为准：https://higress.ai/swagger

用法摘要：

  # 准备（会话内设置环境变量；密码严禁写入任何文件）
  # bash（macOS/Linux）：
  export HIGRESS_CONSOLE_URL="http://<console-host>:<port>"
  export HIGRESS_CONSOLE_PWD="<password>"     # 未设置时脚本会交互式询问（不回显）
  # PowerShell（Windows）：
  $env:HIGRESS_CONSOLE_URL="http://<console-host>:<port>"
  $env:HIGRESS_CONSOLE_PWD="<password>"

  python scripts/higress_console.py check                              # 验证连通与凭据
  python scripts/higress_console.py services                           # 列出已注册服务
  python scripts/higress_console.py service-source add ...             # 创建服务来源
  python scripts/higress_console.py service-source update ... --confirm  # 修改服务来源（危险，需确认）
  python scripts/higress_console.py mcp list                           # 列出 MCP server
  python scripts/higress_console.py mcp get <name>                     # 查看详情（--raw 全文）
  python scripts/higress_console.py mcp put --file x.yaml ...          # 部署（--dry-run 预览）
  python scripts/higress_console.py mcp delete <name> --confirm        # 删除（危险操作）
  python scripts/higress_console.py swagger-to-mcp --file openapi.json [--out mcp.yaml]

安全说明：本脚本不提供 --password 命令行参数（避免密码进入 shell 历史），密码只从
环境变量 HIGRESS_CONSOLE_PWD 读取，未设置时通过 getpass 交互输入；任何输出与报错
均不包含密码。
"""

import argparse
import base64
import getpass
import json
import os
import re
import sys
import urllib.error
import urllib.request

CONSOLE_URL = None
AUTH_HEADER = None

HELP_API_DOC = '字段定义以官方 Console API 文档为准：https://higress.ai/swagger'


# ---------------------------------------------------------------- 输出与退出

def _configure_stdio():
    """Windows 控制台下避免中文乱码/UnicodeEncodeError。

    交互控制台（TTY）：保留本地编码（如 GBK/cp936，可正常显示中文），仅加 errors=replace；
    管道/重定向（非 TTY）：统一 UTF-8，便于与其他工具对接。
    """
    for stream in (sys.stdout, sys.stderr):
        if not hasattr(stream, 'reconfigure'):
            continue
        enc = (getattr(stream, 'encoding', '') or '').lower()
        try:
            if stream.isatty():
                if any(x in enc for x in ('utf', 'gbk', 'cp936', 'gb2312', 'gb18030', 'big5')):
                    stream.reconfigure(errors='replace')
                else:
                    stream.reconfigure(encoding='utf-8', errors='replace')
            else:
                stream.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass


def out(text=''):
    print(text)


def die(message, code=1):
    print('错误: %s' % message, file=sys.stderr)
    sys.exit(code)


# ---------------------------------------------------------------- HTTP 基础
class ConsoleError(Exception):
    """request() 在 raise_errors=True 时抛出的 Console API 错误。"""

    def __init__(self, message, status=None, business=False):
        super(ConsoleError, self).__init__(message)
        self.status = status      # HTTP 状态码（网络错误为 None）
        self.business = business  # True = Console 业务层失败（success=false）


def get_password():
    """密码仅从环境变量或交互输入获取，绝不来自命令行参数。"""
    pwd = os.environ.get('HIGRESS_CONSOLE_PWD')
    if pwd:
        return pwd
    return getpass.getpass('Higress Console 密码（输入不回显）: ')


def request(method, path, body=None, allow_not_found=False, raise_errors=False,
            not_found_statuses=(404,)):
    """发起 Console API 请求，解析 {success, message, data} 包装。

    返回解析后的 dict；allow_not_found 且返回 not_found_statuses 中的状态码/空 data 时返回 None。
    失败（success=false、非 2xx、网络错误）时默认打印原因并以退出码 1 结束；
    raise_errors=True 时改为抛 ConsoleError，由调用方自行判定错误语义。
    兼容性坑：部分 Console 版本对不存在的 mcpServer 名字返回 502 而非 404，
    相关调用点可传 not_found_statuses=(404, 502) 将两者都视为"不存在"。
    """
    def fail(message, status=None, business=False):
        if raise_errors:
            raise ConsoleError(message, status, business)
        die(message)

    url = CONSOLE_URL + path
    data = None
    headers = {'Authorization': AUTH_HEADER}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    status, raw = None, b''
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            status = resp.getcode()
            raw = resp.read()
    except urllib.error.HTTPError as e:
        status = e.code
        try:
            raw = e.read()
        except Exception:
            raw = b''
    except OSError as e:  # 涵盖 URLError/超时等网络错误
        fail('无法连接 Console（%s）：%s。请检查地址 --console / HIGRESS_CONSOLE_URL 是否正确、服务是否可达'
             % (url, getattr(e, 'reason', e)))

    if status == 401:
        fail('认证失败（401）：用户名或密码错误。请检查 --user 与 HIGRESS_CONSOLE_PWD（或重新交互输入）')

    text = raw.decode('utf-8', errors='replace')
    obj = None
    try:
        obj = json.loads(text)
    except ValueError:
        pass

    if allow_not_found and status in not_found_statuses:
        return None
    if status is None or status < 200 or status >= 300:
        fail('HTTP %s（%s %s）：%s' % (status, method, path, text[:300] or '(无响应体)'), status=status)

    if not isinstance(obj, dict):
        fail('响应不是 JSON 对象（%s %s）：%s' % (method, path, text[:200]))
    if obj.get('success') is False:
        msg = str(obj.get('message') or '(Console 未返回 message)')
        hint = ''
        if 'ValidationException' in msg or 'redis' in msg.lower():
            hint = '；提示：PUT /v1/mcpServer 依赖 Redis，请先在 Console 系统设置中配置 Redis（要求 Higress >= 2.1.0）后重试'
        fail('Console 返回失败（%s %s）：%s%s' % (method, path, msg, hint), status=status, business=True)
    data = obj.get('data')
    if allow_not_found and (data is None or data == [] or data == {}):
        return None
    return obj


def read_text_file(path, desc):
    """读取文本文件，文件不存在/非 UTF-8 时给出友好提示。"""
    try:
        with open(path, encoding='utf-8') as f:
            return f.read()
    except UnicodeDecodeError:
        die('%s不是 UTF-8 编码，请转换后重试：%s' % (desc, path))
    except OSError as e:
        die('读取 %s 失败（%s）：%s' % (desc, path, e))


# ---------------------------------------------------------------- 工具函数

def extract_tool_names(yaml_text):
    """从 mcp.yaml 文本中近似提取 tools 列表下的工具名（仅用于差异摘要，不解析改写）。

    依据本 skill 生成的标准格式：tools 下的工具字段为 2 空格缩进，
    args 参数字段为 4 空格缩进，因此只匹配恰好 2 空格缩进的 name: 行。
    注意：tools 内的列表项行（如顶格 "- args:"）属于 tools 块内容，不得作为退出条件。
    """
    names = []
    in_tools = False
    for line in (yaml_text or '').splitlines():
        if re.match(r'^tools:\s*(#.*)?$', line):
            in_tools = True
            continue
        if not in_tools:
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        if not line.startswith((' ', '\t')) and not stripped.startswith('-'):
            in_tools = False  # 离开 tools 块（顶格列表项行属于 tools 块，不退出）
            continue
        m = re.match(r'^  name:\s*["\']?([A-Za-z0-9_.-]+)', line)
        if m:
            names.append(m.group(1))
    return names


def format_service_table(data):
    rows = []
    for svc in data or []:
        name = svc.get('name', '')
        port = svc.get('port', '')
        ns = svc.get('namespace', '')
        proto = svc.get('protocol', '')
        rows.append((name, port, ns, proto))
    if not rows:
        out('（无已注册服务）')
        return
    widths = [max(len(str(r[i])) for r in rows + [('NAME', 'PORT', 'NAMESPACE', 'PROTOCOL')]) for i in range(4)]
    out('%-*s  %-*s  %-*s  %-*s' % (widths[0], 'NAME', widths[1], 'PORT', widths[2], 'NAMESPACE', widths[3], 'PROTOCOL'))
    for r in rows:
        out('%-*s  %-*s  %-*s  %-*s' % (widths[0], str(r[0]), widths[1], str(r[1]), widths[2], str(r[2]), widths[3], str(r[3])))


def print_mcp_summary(name, data):
    raw_conf = (data or {}).get('rawConfigurations') or ''
    tools = extract_tool_names(raw_conf)
    out('MCP server : %s' % name)
    out('type       : %s' % (data or {}).get('type', ''))
    out('description: %s' % (data or {}).get('description', ''))
    domains = (data or {}).get('domains') or []
    out('domains    : %s' % (', '.join(domains) if domains else '(默认)'))
    services = (data or {}).get('services') or []
    out('services   : %s' % ', '.join('%s:%s' % (s.get('name'), s.get('port')) for s in services))
    out('工具列表   : %s' % (', '.join(tools) if tools else '(未能从 rawConfigurations 提取，可用 --raw 查看)'))
    out('rawConfigurations 长度: %d 字符（--raw 查看全文）' % len(raw_conf))


# ---------------------------------------------------------------- 子命令实现

def cmd_check(args):
    resp = request('GET', '/system/info')
    data = resp.get('data') or {}
    out('连接与认证验证通过。')
    out('Console 地址: %s' % CONSOLE_URL)
    out('版本信息   : %s' % json.dumps(data, ensure_ascii=False)[:400])


def cmd_services(args):
    resp = request('GET', '/v1/services')
    out('已注册服务（GET /v1/services）：')
    format_service_table(resp.get('data'))
    out('提示: mcp put 的 --service 参数使用上表中的 NAME:PORT；static 服务来源创建后请以本列表实际显示的服务名为准。')


# 服务来源命名规则（来自 Console 创建表单实测校验）：支持大小写字母、数字与短划线（-），
# 以字母或数字开头、不以短划线结尾，长度不超过 63，不支持点号（如 my.service 会被拒）。
SERVICE_SOURCE_NAME_RE = re.compile(r'^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$')


def validate_service_source(body):
    """服务来源请求体本地预校验（对齐 Console 表单规则），避免发出请求后才被服务端拒绝。"""
    name = str(body.get('name') or '')
    if not SERVICE_SOURCE_NAME_RE.match(name):
        die('服务来源名称 "%s" 不合法。规则：仅支持大小写字母、数字与短划线（-），以字母或数字开头、'
            '不以短划线结尾，长度不超过 63，不支持点号（如 my.service 会被拒）' % name)
    stype = str(body.get('type') or 'static').lower()
    domain = str(body.get('domain') or '')
    port = body.get('port')
    if stype == 'static':
        # static 类型：域名列表只认 IP，格式 ip:port，多个逗号分隔；地址端口写在 domain 里，port 固定填 80
        for part in [p.strip() for p in domain.split(',') if p.strip()]:
            if not re.match(r'^\d{1,3}(\.\d{1,3}){3}(:\d{1,5})?$', part):
                die('static 类型地址只认 IP（格式 ip:port，多个逗号分隔）；"%s" 看起来是域名，'
                    '请改用 --type dns（--domain 填域名、端口用 --port）' % part)
    elif stype == 'dns':
        # dns 类型：域名列表填域名（不带端口），端口用独立的"服务端口"字段（1-65535）
        if ':' in domain:
            die('dns 类型 --domain 应填不带端口的域名（端口请用 --port 传入）；当前值：%s' % domain)
        if port is None:
            die('dns 类型必须用 --port 传入服务端口（1-65535）')
    if port is not None and not (1 <= int(port) <= 65535):
        die('端口必须在 1-65535 之间，当前为：%s' % port)
    proto = body.get('protocol')
    if proto is not None and str(proto).lower() not in ('http', 'https', 'grpc', 'grpcs'):
        die('--protocol 取值应为 HTTP/HTTPS/gRPC/gRPCS 之一，当前为：%s' % proto)


def build_service_source_body(p):
    """构造服务来源请求体；p 为 argparse.Namespace 或同名字段的 dict。"""
    if p.get('json_file'):
        with open(p['json_file'], encoding='utf-8') as f:
            body = json.load(f)
        if not isinstance(body, dict):
            die('--json-file 内容必须是 JSON 对象')
        return body
    if not p.get('name') or not p.get('domain'):
        die('service-source 需要 --name 与 --domain，或用 --json-file 传完整请求体')
    body = {'name': p['name'], 'type': p.get('type') or 'static'}
    if p.get('domain'):
        body['domain'] = p['domain']  # static：IP:port（多个逗号分隔）；dns：域名（不带端口）
    stype = str(p.get('type') or 'static').lower()
    if p.get('port') is not None:
        body['port'] = p['port']
    elif stype != 'dns':
        body['port'] = 80  # 官方 schema：static 等类型固定填 80；dns 必须显式传 --port（由校验拦截）
    if p.get('protocol'):
        body['protocol'] = p['protocol'].lower()  # 不传则不提交该字段，即"未指定"
    return body


def cmd_service_source(args):
    body = build_service_source_body(vars(args))
    name = body.get('name') or args.name
    if not name:
        die('缺少服务来源名称（--name 或 --json-file 内 name 字段）')
    validate_service_source(body)
    if args.subcommand == 'add':
        resp = request('POST', '/v1/service-sources', body)
        out('服务来源创建请求已提交（POST /v1/service-sources）：%s' % (resp.get('message') or '成功'))
    else:
        ss_path = '/v1/service-sources/' + urllib.request.quote(name, safe='')
        existing = request('GET', ss_path, allow_not_found=True)
        if existing is None:
            out('未读到现有服务来源（不存在或端点不支持单个查询，已跳过读回）。')
        else:
            cur = existing.get('data') or {}
            out('现有服务来源: name=%s type=%s domain=%s port=%s protocol=%s'
                % (cur.get('name'), cur.get('type'), cur.get('domain'), cur.get('port'), cur.get('protocol')))
        out('影响面: 更新会直接影响依赖该服务来源的线上路由与服务解析。')
        if not args.confirm:
            die('更新是写操作：必须加 --confirm 才会执行。确认影响面后重新运行')
        resp = request('PUT', ss_path, body)
        out('服务来源更新请求已提交（PUT /v1/service-sources/{name}）：%s' % (resp.get('message') or '成功'))
    out('请用 services 命令确认该服务已出现，再继续 mcp put。')
    out('注意: 更新（update）时官方 schema 要求携带 version 字段，可用 --json-file 提供完整请求体。%s' % HELP_API_DOC)


def cmd_mcp_list(args):
    resp = request('GET', '/v1/mcpServer')
    items = resp.get('data') or []
    if not items:
        out('（当前没有 MCP server）')
        return
    out('%-30s %-12s %s' % ('NAME', 'TYPE', 'TOOLS'))
    for it in items:
        tools = extract_tool_names(it.get('rawConfigurations') or '')
        out('%-30s %-12s %s' % (it.get('name', ''), it.get('type', ''), ', '.join(tools) or '-'))


def cmd_mcp_get(args):
    path = '/v1/mcpServer/' + urllib.request.quote(args.name, safe='')
    # 兼容性坑：部分 Console 版本对不存在的 mcpServer 返回 502 而非 404，两者都视为不存在
    resp = request('GET', path, allow_not_found=True, not_found_statuses=(404, 502))
    if resp is None:
        die('MCP server "%s" 不存在（此 Console 版本可能以 502 而非 404 表示不存在）' % args.name)
    data = resp.get('data') or {}
    if args.raw:
        out(data.get('rawConfigurations') or '(rawConfigurations 为空)')
    else:
        print_mcp_summary(args.name, data)


def extract_backend_urls(yaml_text):
    """从 mcp.yaml 文本中提取各工具 requestTemplate.url（不依赖 PyYAML，正则逐行）。
    兼容折行的 url: 续行；模板变量 {{...}} 与 <> 占位主机无法推导，原样返回由调用方报错。"""
    urls = []
    pending = False
    for line in (yaml_text or '').splitlines():
        s = line.strip()
        m = re.match(r'^url:\s*"([^"]+)"', s)
        if not m:
            m = re.match(r"^url:\s*'([^']+)'", s)
        if not m:
            m = re.match(r'^url:\s*(\S+)', s)
        if m:
            urls.append(m.group(1))
            pending = False
        elif s == 'url:':
            pending = True
        elif pending:
            m2 = re.match(r'^"?([^"]+)"?\s*$', s)
            if m2 and m2.group(1):
                urls.append(m2.group(1).strip().strip('"').strip("'"))
            pending = False
    return urls


def derive_service_source(raw_conf):
    """未传 --service 时，从 mcp.yaml 的 requestTemplate.url 自动推导服务来源（主机/端口/协议/类型/名称）。
    推导失败（无 url、多 host 不一致、含模板变量/占位主机、名称不合法）时 die 并要求显式 --service。"""
    urls = extract_backend_urls(raw_conf)
    if not urls:
        die('mcp.yaml 中未找到 requestTemplate.url，无法自动推导上游服务；请用 --service "<名称:端口>" 显式指定')
    infos = []
    for u in urls:
        if '{{' in u or '<' in u:
            die('url 含模板变量或占位主机（%s），无法自动推导上游服务；请用 --service 显式指定' % u)
        m = re.match(r'^(https?)://([^/]+)', u)
        if not m:
            die('url 不是 http/https 绝对地址（%s），无法自动推导上游服务；请用 --service 显式指定' % u)
        scheme, netloc = m.group(1), m.group(2)
        host, _, port_s = netloc.rpartition(':')
        if not host or not port_s.isdigit():
            host, port_s = netloc, None
        port = int(port_s) if port_s else (443 if scheme == 'https' else 80)
        infos.append((host.lower(), port, scheme))
    hosts = sorted(set(h for h, _, _ in infos))
    if len(hosts) > 1:
        die('各工具的后端主机不一致（%s），无法自动推导唯一服务来源；请用 --service "<名称:端口>" 显式指定，或统一接口地址' % ', '.join(hosts))
    host = hosts[0]
    port = infos[0][1]
    scheme = infos[0][2]
    proto = 'HTTPS' if scheme == 'https' else 'HTTP'
    is_ip = bool(re.match(r'^\d{1,3}(\.\d{1,3}){3}$', host))
    stype = 'static' if is_ip else 'dns'
    name = host.replace('.', '-')
    try:
        validate_service_source({'name': name, 'type': stype, 'domain': host if not is_ip else '%s:%d' % (host, port),
                                 'port': 80 if is_ip else port})
    except SystemExit:
        die('由主机推导的服务来源名称 "%s" 不符合 Console 命名规则，无法自动注册；'
            '请用 --service "<名称:端口>" 指定已注册服务，或先用 service-source add 自定义名称创建' % name)
    return {'host': host, 'port': port, 'scheme': scheme, 'protocol': proto,
            'type': stype, 'name': name, 'is_ip': is_ip}


def auto_resolve_service(raw_conf, args):
    """自动服务来源：先校验（GET /v1/services 宽松匹配），已注册则复用，未注册则 POST 自动创建并复核。
    返回用于 PUT services[] 的 (服务名, 端口)。"""
    d = derive_service_source(raw_conf)
    out('自动服务来源推导（来自 mcp.yaml 的 requestTemplate.url）：')
    out('  后端主机 : %s（%s）' % (d['host'], 'IP' if d['is_ip'] else '域名'))
    out('  端口/协议: %d / %s' % (d['port'], d['protocol']))
    out('  来源类型 : %s' % d['type'])
    out('  推导名称 : %s' % d['name'])
    out('校验已注册服务（GET /v1/services）：')
    resp = request('GET', '/v1/services')
    services = resp.get('data') or []
    for s in services:
        sname = str(s.get('name') or '')
        base = sname.split('.')[0]
        # 宽松匹配：服务名等于推导名、带类型后缀（推导名.static / 推导名.dns），或域名/主机相同；若返回结构含端口则一并比对
        if base == d['name'] or d['host'] in (str(s.get('domain') or ''), sname):
            sport = s.get('port')
            if sport in (None, '', d['port']):
                use_port = int(sport) if sport not in (None, '') else d['port']
                out('  已注册，复用现有服务：%s:%s' % (sname, use_port))
                return sname, use_port
    out('  未注册，自动创建服务来源（POST /v1/service-sources）：')
    if d['is_ip']:
        ss = {'name': d['name'], 'type': 'static', 'domain': '%s:%d' % (d['host'], d['port']),
              'port': 80, 'protocol': d['protocol'].lower()}
    else:
        ss = {'name': d['name'], 'type': 'dns', 'domain': d['host'],
              'port': d['port'], 'protocol': d['protocol'].lower()}
    out('  请求体: %s' % json.dumps(ss, ensure_ascii=False))
    r = request('POST', '/v1/service-sources', ss)
    out('已自动创建服务来源 %s（%s）' % (d['name'], r.get('message') or '成功'))
    out('复核已注册服务（GET /v1/services），取回实际服务名与端口：')
    resp2 = request('GET', '/v1/services')
    for s in resp2.get('data') or []:
        sname = str(s.get('name') or '')
        base = sname.split('.')[0]
        if base == d['name'] or d['host'] in (str(s.get('domain') or ''), sname):
            sport = s.get('port')
            use_port = int(sport) if sport not in (None, '') else d['port']
            out('  已确认注册，PUT 将使用：%s:%s' % (sname, use_port))
            return sname, use_port
    die('服务来源 %s 创建后未在 GET /v1/services 中找到对应服务（部分类型可能需要额外配置），'
        '请执行 services 复核后用 --service 显式指定' % d['name'])


def build_mcp_put_payload(args, raw_configurations, svc_name, svc_port):
    payload = {
        'name': args.name,
        'description': args.description or '',
        'type': 'OPEN_API',
        'domains': [d.strip() for d in (args.domains or '').split(',') if d.strip()],
        'services': [{'name': svc_name, 'port': int(svc_port), 'version': '1.0', 'weight': 100}],
        'rawConfigurations': raw_configurations,
    }
    return payload


def cmd_mcp_put(args):
    raw_conf = read_text_file(args.file, 'mcp.yaml 文件')
    if not raw_conf.strip():
        die('--file 文件内容为空：%s' % args.file)

    # --service 显式指定优先；未传时默认自动推导/校验/注册服务来源（--no-auto-source 关闭）
    if args.service:
        svc_name, _, svc_port = args.service.rpartition(':')
        if not svc_name or not svc_port.isdigit():
            die('--service 格式应为 <服务名:端口>，如 my-upstream-service:8080（服务名与端口以 services 命令显示为准）')
        auto = False
    elif args.no_auto_source:
        die('未传 --service 且已用 --no-auto-source 关闭自动服务来源：请二选一——'
            '用 --service "<服务名:端口>" 显式指定，或去掉 --no-auto-source 由脚本按 mcp.yaml 接口地址自动推导注册')
    else:
        svc_name, svc_port = None, None
        auto = True

    if args.dry_run:
        if auto:
            d = derive_service_source(raw_conf)  # 纯本地推导，不发请求；不合法时会 die 并提示用 --service
            out('【dry-run】未传 --service，将自动校验并按需注册服务来源（正式执行时生效）：')
            out('  后端主机 %s（%s），端口 %d，协议 %s，来源类型 %s' % (d['host'], 'IP' if d['is_ip'] else '域名', d['port'], d['protocol'], d['type']))
            out('  推导名称 %s：已注册则复用；未注册则自动创建（POST /v1/service-sources，新增写操作、无需 --confirm）' % d['name'])
            d_svc = (d['name'], d['port'])
        else:
            d_svc = (svc_name, svc_port)
        preview = dict(build_mcp_put_payload(args, raw_conf, d_svc[0], d_svc[1]))
        rc = preview.get('rawConfigurations') or ''
        if len(rc) > 600:
            preview['rawConfigurations'] = rc[:600] + '\n...（已截断，完整内容共 %d 字符）' % len(rc)
        out('【dry-run】以下为将要提交的 JSON payload（未发送任何请求）：')
        out('PUT %s/v1/mcpServer' % CONSOLE_URL if CONSOLE_URL else 'PUT <console>/v1/mcpServer')
        out(json.dumps(preview, ensure_ascii=False, indent=2))
        return

    if auto:
        svc_name, svc_port = auto_resolve_service(raw_conf, args)
    else:
        # 上游服务注册预检：确认 --service 指定的 名称:端口 已在网关注册（显式 --service 时保留）
        svc_resp = request('GET', '/v1/services')
        matched = any(str(s.get('name')) == svc_name and str(s.get('port')) == str(svc_port)
                      for s in svc_resp.get('data') or [])
        if not matched:
            out('警告: 未在已注册服务列表中找到 %s:%s。请先执行 services 复核实际名称与端口，或用 service-source add 创建。'
                % (svc_name, svc_port))
            if not args.yes:
                die('上游服务预检未通过且未加 --yes，已中止。')

    payload = build_mcp_put_payload(args, raw_conf, svc_name, svc_port)

    # 存在性检查：已存在则打印差异摘要，要求 --yes 确认覆盖。
    # 兼容性坑：部分 Console 版本对不存在的 mcpServer 返回 502 而非 404，两者都视为"不存在"继续走 PUT；
    # 其他状态码仍按错误处理。
    path = '/v1/mcpServer/' + urllib.request.quote(args.name, safe='')
    existing = request('GET', path, allow_not_found=True, not_found_statuses=(404, 502))
    if existing is not None:
        old_conf = (existing.get('data') or {}).get('rawConfigurations') or ''
        old_tools = extract_tool_names(old_conf)
        new_tools = extract_tool_names(raw_conf)
        out('已存在同名 MCP server "%s"，差异摘要：' % args.name)
        out('  原有工具（%d 个）: %s' % (len(old_tools), ', '.join(old_tools) or '-'))
        out('  新配置工具（%d 个）: %s' % (len(new_tools), ', '.join(new_tools) or '-'))
        removed = [t for t in old_tools if t not in new_tools]
        added = [t for t in new_tools if t not in old_tools]
        if removed:
            out('  将被移除: %s' % ', '.join(removed))
        if added:
            out('  新增    : %s' % ', '.join(added))
        if not args.yes:
            die('覆盖前需确认：请加 --yes 重新执行以确认覆盖既有配置（rawConfigurations 将被整体替换）')

    resp = request('PUT', '/v1/mcpServer', payload)
    out('PUT /v1/mcpServer 提交成功：%s' % (resp.get('message') or '成功'))

    # 读回验证（同样兼容 502 表示不存在的 Console 版本）
    verify = request('GET', path, allow_not_found=True, not_found_statuses=(404, 502))
    if verify is None:
        die('读回验证失败：PUT 后未查询到 "%s"（此 Console 版本可能以 502 表示不存在），请在 Console 界面人工核查' % args.name)
    remote = ((verify.get('data') or {}).get('rawConfigurations') or '')
    if remote.strip() != raw_conf.strip():
        out('警告: 读回的 rawConfigurations 与提交内容不一致（远端 %d 字符 / 本地 %d 字符），请用 mcp get --raw 人工核查'
            % (len(remote), len(raw_conf)))
        sys.exit(1)
    out('读回验证通过：rawConfigurations 与本地文件一致。')
    if args.gateway_base:
        base = args.gateway_base.rstrip('/')
        out('MCP 客户端连接地址（部署成功后 Higress 自动暴露，两个接入点并存）：')
        out('  SSE             : %s/mcp-servers/%s/sse' % (base, args.name))
        out('  Streamable HTTP : %s/mcp-servers/%s' % (base, args.name))
    else:
        out('MCP 客户端连接地址（网关地址脚本无法自动得知，请以实际环境为准；提供 --gateway-base 可输出完整地址）：')
        out('  SSE             : http://<higress-gateway-ip>/mcp-servers/%s/sse' % args.name)
        out('  Streamable HTTP : http://<higress-gateway-ip>/mcp-servers/%s' % args.name)


def cmd_mcp_delete(args):
    if not args.confirm:
        die('删除是危险操作：必须加 --confirm 才会执行。先执行 mcp get <name> 确认目标后再来')
    path = '/v1/mcpServer/' + urllib.request.quote(args.name, safe='')
    # 兼容性坑：部分 Console 版本对不存在的 mcpServer 返回 502 而非 404，两者都视为不存在
    existing = request('GET', path, allow_not_found=True, not_found_statuses=(404, 502))
    if existing is None:
        die('MCP server "%s" 不存在，无需删除（此 Console 版本可能以 502 而非 404 表示不存在）' % args.name)
    tools = extract_tool_names((existing.get('data') or {}).get('rawConfigurations') or '')
    out('即将删除 MCP server: %s' % args.name)
    if tools:
        out('其包含的工具: %s' % ', '.join(tools))
    out('影响面: 关联路由 mcp-server-%s 与 mcp-server 插件配置将一并删除，线上 MCP 客户端立即不可用；' % args.name)
    out('      误删可通过重新 PUT 同名配置恢复。')
    resp = request('DELETE', path)
    out('DELETE 已执行：%s' % (resp.get('message') or '成功'))


def cmd_swagger_to_mcp(args):
    content = read_text_file(args.file, 'OpenAPI/Swagger 文件')
    if not content.strip():
        die('--file 文件内容为空：%s' % args.file)
    try:
        resp = request('POST', '/v1/mcpServer/swaggerToMcpConfig', {'content': content}, raise_errors=True)
    except ConsoleError as e:
        if e.status == 404 or e.business:
            die('swaggerToMcpConfig 调用失败：%s；该能力依赖 Console 镜像内置脚本，当前 Console 可能不支持，请降级为手工编写 mcp.yaml' % e)
        die(str(e))  # 401/网络等错误原样透出，不误导为能力缺失
    data = resp.get('data')
    if not isinstance(data, str) or not data.strip():
        die('返回 data 为空，无法生成初稿；请降级为手工编写 mcp.yaml')
    if args.out:
        with open(args.out, 'w', encoding='utf-8', newline='\n') as f:
            f.write(data)
        out('初稿已写入 %s（%d 字符），请按本 skill 规范精修后再部署。' % (args.out, len(data)))
    else:
        out('生成的 mcp.yaml 初稿如下（可加 --out <file> 写入文件）：')
        out('----------------------------------------')
        out(data)
        out('----------------------------------------')
    out('提示: 初稿质量有限，务必按 reference.md 的字段规范与描述规范精修。')


# ---------------------------------------------------------------- 参数解析

def build_parser():
    parser = argparse.ArgumentParser(
        prog='higress_console.py',
        description='Higress Console API 命令行封装（随 skill api-doc-to-higress-mcp 发布，仅 Python ≥ 3.7 标准库）。'
                    '密码仅从环境变量 HIGRESS_CONSOLE_PWD 或交互输入获取，不提供命令行密码参数。')
    parser.add_argument('--console', default=os.environ.get('HIGRESS_CONSOLE_URL'),
                        help='Console 地址（管理面），如 http://<console-host>:<port>；也可用环境变量 HIGRESS_CONSOLE_URL')
    parser.add_argument('--user', default='admin', help='Console 用户名（默认 admin）')

    sub = parser.add_subparsers(dest='command', required=True)

    sub.add_parser('check', help='验证 Console 地址与凭据连通（GET /system/info）')

    sub.add_parser('services', help='列出网关已注册服务（GET /v1/services）')

    p_ss = sub.add_parser('service-source', help='创建/修改服务来源（字段以官方文档为准）')
    ss_sub = p_ss.add_subparsers(dest='subcommand', required=True)
    for name, method_hint in (('add', 'POST /v1/service-sources'),
                              ('update', 'PUT /v1/service-sources/{name}，危险操作，需 --confirm')):
        p = ss_sub.add_parser(name, help='%s（%s）。%s' % (name, method_hint, HELP_API_DOC))
        p.add_argument('--name', help='服务来源名称（仅支持字母/数字/短划线，字母或数字开头、不以短划线结尾，≤63 字符，不支持点号）')
        p.add_argument('--type', default='static',
                       help='类型：nacos/nacos2/nacos3/zookeeper/consul/eureka/static/dns（默认 static）')
        p.add_argument('--domain', help='static 类型填 IP:port（只认 IP，多个地址逗号分隔）；dns 类型填域名（不带端口，端口用 --port）')
        p.add_argument('--port', type=int, default=None, help='服务端口：dns 类型必传（1-65535）；static 类型官方要求固定填 80（地址端口写在 --domain）')
        p.add_argument('--protocol', default=None, help='服务协议：HTTP/HTTPS/gRPC/gRPCS；不传则不提交该字段（即"未指定"）')
        p.add_argument('--json-file', help='直接提供完整请求体 JSON 文件（覆盖上面各项；不确定字段时推荐，%s）' % HELP_API_DOC)
        if name == 'update':
            p.add_argument('--confirm', action='store_true',
                           help='确认更新（必须提供；更新会直接影响依赖该服务来源的线上路由）')

    p_mcp = sub.add_parser('mcp', help='MCP server 管理')
    mcp_sub = p_mcp.add_subparsers(dest='subcommand', required=True)
    mcp_sub.add_parser('list', help='列出全部 MCP server（GET /v1/mcpServer）')

    p_get = mcp_sub.add_parser('get', help='查看指定 MCP server（GET /v1/mcpServer/{name}）')
    p_get.add_argument('name', help='MCP server 名称')
    p_get.add_argument('--raw', action='store_true', help='输出 rawConfigurations 全文（默认输出工具名摘要）')

    p_put = mcp_sub.add_parser('put', help='部署/更新 MCP server（PUT /v1/mcpServer；自动同名检查、读回验证）')
    p_put.add_argument('--file', required=True, help='mcp.yaml 文件路径（原文作为 rawConfigurations 提交，不解析改写）')
    p_put.add_argument('--name', required=True, help='MCP server 名称（如 my-service-mcp）')
    p_put.add_argument('--service', default=None,
                       help='上游服务，格式 <服务名:端口>（以 services 命令显示为准）；不传时默认从 mcp.yaml 的 requestTemplate.url 自动推导：先校验是否已注册，未注册则自动创建服务来源')
    p_put.add_argument('--no-auto-source', action='store_true',
                       help='关闭自动服务来源推导/注册；与 --service 二选一，都不提供时报错')
    p_put.add_argument('--description', default=None, help='MCP server 描述（可选）')
    p_put.add_argument('--domains', default=None, help='生效域名，逗号分隔（可选，默认不限）')
    p_put.add_argument('--dry-run', action='store_true',
                       help='只打印将要提交的 JSON payload（rawConfigurations 截断显示），不发送任何请求')
    p_put.add_argument('--yes', action='store_true', help='同名 MCP server 已存在时确认覆盖（否则脚本会拒绝执行）')
    p_put.add_argument('--gateway-base', default=None,
                       help='Higress 网关对外地址（数据面），如 http://<gateway-host>:<port>；提供时输出完整的 SSE 与 Streamable HTTP 两个客户端连接地址，缺省时占位输出')

    p_del = mcp_sub.add_parser('delete', help='删除 MCP server（DELETE /v1/mcpServer/{name}，危险操作）')
    p_del.add_argument('name', help='MCP server 名称')
    p_del.add_argument('--confirm', action='store_true',
                       help='确认删除（必须提供；删除会连同关联路由与插件配置，线上客户端立即不可用）')

    p_sw = sub.add_parser('swagger-to-mcp', help='OpenAPI/Swagger JSON 转 mcp.yaml 初稿（POST /v1/mcpServer/swaggerToMcpConfig）')
    p_sw.add_argument('--file', required=True, help='OpenAPI/Swagger JSON 文件路径')
    p_sw.add_argument('--out', default=None, help='初稿输出文件路径（缺省打印到终端）')

    return parser


def main(argv=None):
    if sys.version_info < (3, 7):
        die('需要 Python 3.7+，当前为 %s' % sys.version.split()[0])
    _configure_stdio()
    args = build_parser().parse_args(argv)

    # dry-run 纯本地预览，不需要 Console 地址与凭据
    is_put_dry_run = args.command == 'mcp' and args.subcommand == 'put' and args.dry_run

    global CONSOLE_URL, AUTH_HEADER
    if is_put_dry_run:
        CONSOLE_URL = (args.console or '<console>').rstrip('/')
    else:
        if not args.console:
            die('缺少 Console 地址：请用 --console 或设置环境变量 HIGRESS_CONSOLE_URL（形如 http://<console-host>:<port>）')
        CONSOLE_URL = args.console.rstrip('/')
        pwd = get_password()
        AUTH_HEADER = 'Basic ' + base64.b64encode(('%s:%s' % (args.user, pwd)).encode('utf-8')).decode('ascii')

    if args.command == 'check':
        cmd_check(args)
    elif args.command == 'services':
        cmd_services(args)
    elif args.command == 'service-source':
        cmd_service_source(args)
    elif args.command == 'mcp':
        if args.subcommand == 'list':
            cmd_mcp_list(args)
        elif args.subcommand == 'get':
            cmd_mcp_get(args)
        elif args.subcommand == 'put':
            cmd_mcp_put(args)
        elif args.subcommand == 'delete':
            cmd_mcp_delete(args)
    elif args.command == 'swagger-to-mcp':
        cmd_swagger_to_mcp(args)


if __name__ == '__main__':
    main()
