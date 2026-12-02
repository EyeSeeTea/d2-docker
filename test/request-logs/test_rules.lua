-- Unit tests for the gateway request logs modules (rules + redaction). Run: test/request-logs/run.sh

local test_dir = arg[0]:match("^(.*)/[^/]*$") or "."
package.path = test_dir .. "/../../src/d2_docker/config/gateway/?.lua;" .. package.path

local cjson = require "cjson.safe"
local rules = require "request_logs.rules"
local har = require "request_logs.har"

-- Keep [] and {} apart when re-encoding the configs of the cases
local json = cjson.new()
json.decode_array_with_array_mt(true)

local passed, failed = 0, 0

local function check(ok, description)
    if ok then
        passed = passed + 1
    else
        failed = failed + 1
        print("✘ " .. description)
    end
end

local function read_file(path)
    local file = assert(io.open(path, "r"))
    local text = file:read("*a")
    file:close()
    return text
end

local function config_text(case)
    return case.configText or json.encode(case.config)
end

local cases = assert(json.decode(read_file(test_dir .. "/rules-cases.json")))

-- Rules

for _, case in ipairs(cases.matching) do
    local ok, config = pcall(rules.parse, config_text(case))
    check(ok, case.comment .. ": config should be valid: " .. tostring(config))

    if ok then
        for _, request in ipairs(case.requests) do
            local values = { method = request.method, url = request.url, status = request.status }
            local matched = rules.match(config.rules, values)
            local description = string.format("%s: %s %s %s -> expected %s",
                case.comment, request.method, request.url, request.status or "(no status)", tostring(request.expected))
            check(matched == request.expected, description)
        end
    end
end

for _, case in ipairs(cases.invalid) do
    local ok, err = pcall(rules.parse, config_text(case))
    check(not ok, case.comment .. ": config should be invalid")
    if not ok and case.error then
        local description = string.format("%s: error should contain %q (got %q)", case.comment, case.error, err)
        check(err:find(case.error, 1, true) ~= nil, description)
    end
end

-- Redaction

local redactions = {
    { "application/json", '{"username":"admin","password":"district"}', '{"username":"admin","password":"<redacted>"}' },
    -- Body truncated inside the value (maxBodyBytes)
    { "application/json", '{"username":"admin","password":"distr', '{"username":"admin","password":"<redacted>"' },
    { "application/json", '{"password":"a\\', '{"password":"<redacted>"' },
    -- Other secret keys
    { "application/json", '{"accessToken":"a","refresh_token":"b","clientSecret":"c"}',
        '{"accessToken":"<redacted>","refresh_token":"<redacted>","clientSecret":"<redacted>"}' },
    { "application/json", '{"auth":{"type":"api-query-params","apiKey":"a","passwd":"b"}}',
        '{"auth":{"type":"api-query-params","apiKey":"<redacted>","passwd":"<redacted>"}}' },
    -- Not "key": DHIS2 system settings
    { "application/json", '{"keyFlag":"x","key":"y"}', '{"keyFlag":"x","key":"y"}' },
    -- Personal access tokens anywhere (POST /api/apiToken response)
    { "application/json", '{"response":{"uid":"abc","key":"d2pat_a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P61234567890"}}',
        '{"response":{"uid":"abc","key":"<redacted>"}}' },
    { "text/plain", "token d2pat_abc123 used", "token <redacted> used" },
    { "application/json", '{"response":{"key":"d2p_a849Fh0zfk18REUwzNyCH29vGrMpRQnLdG0WM2MdawQt2e0xnT"}}',
        '{"response":{"key":"<redacted>"}}' },
    { "text/plain", "xd2p_abc", "xd2p_abc" },
    { "application/x-www-form-urlencoded", "token=a&access_token=b&x=1", "token=<redacted>&access_token=<redacted>&x=1" },
    { "application/json", '{"userCredentials":{"password": "a\\"b"},"x":1}', '{"userCredentials":{"password": "<redacted>"},"x":1}' },
    { "application/json", '{"oldPassword":"a","newPassword":"b"}', '{"oldPassword":"<redacted>","newPassword":"<redacted>"}' },
    { "application/json;charset=UTF-8", '{"PASSWORD":"a"}', '{"PASSWORD":"<redacted>"}' },
    { "application/x-www-form-urlencoded", "j_username=admin&j_password=district&x=1", "j_username=admin&j_password=<redacted>&x=1" },
    { "application/x-www-form-urlencoded", "password=a", "password=<redacted>" },
    { "application/json", '{"name":"password reset","x":"a=b"}', '{"name":"password reset","x":"a=b"}' },
}

for _, redaction in ipairs(redactions) do
    local mime_type, body, expected = unpack(redaction)
    local actual = har.redact_body(body, mime_type, false)
    check(actual == expected, string.format("redact %s %s -> %s (got %s)", mime_type, body, expected, actual))
end

-- Secret path (POST /api/systemSettings/keyBingMapsApiKey): an unstructured body is the secret
local secret_path_redactions = {
    { "text/plain", "abc123", "<redacted>" },
    { "application/json", '"abc123"', "<redacted>" },
    { "application/octet-stream", "\181\0abc", "<redacted>" },
    { "application/json", '{"keyBingMapsApiKey":"abc","x":1}', '{"keyBingMapsApiKey":"<redacted>","x":1}' },
    { "application/json", ' [{"id":"x"}]', ' [{"id":"x"}]' },
    { "application/x-www-form-urlencoded", "value=abc&x=1", "value=<redacted>&x=1" },
}

for _, redaction in ipairs(secret_path_redactions) do
    local mime_type, body, expected = unpack(redaction)
    local actual = har.redact_body(body, mime_type, true)
    check(actual == expected, string.format("redact (secret path) %s %q -> %q (got %q)", mime_type, body, expected, actual))
end

local paths = {
    { "http://host/api/systemSettings/keyBingMapsApiKey", true },
    { "http://host/api/systemSettings/keyEmailPassword/", true },
    { "http://host/api/apiToken", true },
    { "http://host/api/systemSettings/keyApplicationTitle", false },
    { "http://host/api/token/x", false },
    { "http://host/api/me", false },
}

for _, path in ipairs(paths) do
    check(har.is_secret_path(path[1]) == path[2], string.format("is_secret_path %s -> %s", path[1], tostring(path[2])))
end

local urls = {
    { "http://host/api/systemSettings/keyGoogleMapsApiKey?value=abc", "http://host/api/systemSettings/keyGoogleMapsApiKey?value=<redacted>" },
    { "http://host/api/systemSettings/keyApplicationTitle?value=abc", "http://host/api/systemSettings/keyApplicationTitle?value=abc" },
    { "http://host/api/me", "http://host/api/me" },
    { "http://host/api/x?a=1&token=abc&b=2", "http://host/api/x?a=1&token=<redacted>&b=2" },
    { "http://host/restore?Password=a", "http://host/restore?Password=<redacted>" },
    { "http://host/api/x?q=d2pat_abc", "http://host/api/x?q=<redacted>" },
}

for _, url in ipairs(urls) do
    local actual = har.redact_url(url[1])
    check(actual == url[2], string.format("redact url %s -> %s (got %s)", url[1], url[2], actual))
end

-- Bodies: text or base64

local utf8_trims = {
    { "abc", "abc" },
    { "caf\195\169", "caf\195\169" }, -- é complete
    { "caf\195", "caf" }, -- é cut after its first byte
    { "x\226\130", "x" }, -- € (3 bytes) cut after 2
    { "x\240\159\152", "x" }, -- 4-byte emoji cut after 3
    { "x\240\159\152\128", "x\240\159\152\128" },
    { "", "" },
}

for _, trim in ipairs(utf8_trims) do
    local actual = har.trim_partial_utf8(trim[1])
    check(actual == trim[2], string.format("trim_partial_utf8 %q -> %q (got %q)", trim[1], trim[2], actual))
end

local function check_body_text(body, truncated, expected_text, expected_encoding)
    local text, encoding = har.body_text(body, truncated)
    check(text == expected_text and encoding == expected_encoding,
        string.format("body_text %q (truncated: %s) -> %q %s (got %q %s)", body, tostring(truncated),
            expected_text, tostring(expected_encoding), text, tostring(encoding)))
end

check_body_text('{"name":"caf\195\169"}', false, '{"name":"caf\195\169"}', nil)
check_body_text("PK\3\4\181\0", false, ngx.encode_base64("PK\3\4\181\0"), "base64")
-- Truncated inside a multibyte character: still text
check_body_text('{"name":"caf\195', true, '{"name":"caf', nil)
-- Not truncated: an incomplete sequence is binary
check_body_text('caf\195', false, ngx.encode_base64("caf\195"), "base64")

-- A binary request body is base64-encoded, so the HAR document is valid UTF-8 JSON
local capture = {
    started = 0, time_ms = 1, method = "POST", url = "http://host/api/metadata?token=abc", query_string = "token=abc",
    http_version = "HTTP/1.1", status = 200, server_address = "127.0.0.1",
    request_headers = { ["content-type"] = "application/zip" },
    request_body = "PK\3\4\181\0", request_body_truncated = false, request_body_size = 6,
    response_headers = { ["content-type"] = "application/json" },
    response_body = "{}", response_body_truncated = false, response_body_size = 2,
}
local entry = har.build(capture, "admin").log.entries[1]
check(entry.request.postData.text == ngx.encode_base64(capture.request_body), "binary request body: base64 text")
check(entry.request.postData._encoding == "base64", "binary request body: _encoding")
check(entry.comment == "user=admin, request body base64", "binary request body: comment (got " .. entry.comment .. ")")
check(entry.request.url == "http://host/api/metadata?token=<redacted>", "request url redacted")
check(entry.request.queryString[1].value == "<redacted>", "query string redacted")
local _, _, utf8_err = ngx.re.find(cjson.encode(har.build(capture, "admin")), "", "ujo")
check(not utf8_err, "binary request body: HAR document is valid UTF-8")

-- Secret path in a whole entry: body, url and query string
local setting = har.build({
    started = 0, time_ms = 1, method = "POST", url = "http://host/api/systemSettings/keyBingMapsApiKey?value=abc",
    query_string = "value=abc", http_version = "HTTP/1.1", status = 200, server_address = "127.0.0.1",
    request_headers = { ["content-type"] = "text/plain" }, request_body = "abc", request_body_truncated = false,
    request_body_size = 3, response_headers = { ["content-type"] = "text/plain" }, response_body = "abc",
    response_body_truncated = false, response_body_size = 3,
}, "admin").log.entries[1]
check(setting.request.postData.text == "<redacted>", "secret path: request body redacted")
check(setting.response.content.text == "<redacted>", "secret path: text response redacted")
check(setting.request.url:find("value=<redacted>", 1, true) ~= nil, "secret path: url value redacted")
check(setting.request.queryString[1].value == "<redacted>", "secret path: queryString value redacted")

-- The server echoes the value: "System setting 'keyBingMapsApiKey' set to value '...'"
local echo_response = '{"status":"OK","message":"System setting \'keyBingMapsApiKey\' set to value \'%s\'."}'
local echo_cases = {
    { "text/plain", "Secret1234", "" },
    { "application/json", ' "Secret1234" ', "" },
    { "application/x-www-form-urlencoded", "value=Secret1234", "" },
    { nil, nil, "value=Secret1234" },
}
for _, case in ipairs(echo_cases) do
    local mime_type, body, query_string = unpack(case)
    local echoed = har.build({
        started = 0, time_ms = 1, method = "POST", url = "http://host/api/systemSettings/keyBingMapsApiKey?" .. query_string,
        query_string = query_string, http_version = "HTTP/1.1", status = 200, server_address = "127.0.0.1",
        request_headers = { ["content-type"] = mime_type }, request_body = body, request_body_truncated = false,
        request_body_size = body and #body or 0, response_headers = { ["content-type"] = "application/json" },
        response_body = echo_response:format("Secret1234"), response_body_truncated = false, response_body_size = 80,
    }, "admin").log.entries[1]
    check(echoed.response.content.text == echo_response:format("<redacted>"),
        string.format("secret path: echoed value redacted (%s %s %s): %s", tostring(mime_type), tostring(body),
            query_string, echoed.response.content.text))
end
check(har.redact_values("abc", { "ab" }) == "abc", "redact_values: short values skipped")
check(har.redact_values("a.b a.b", { "a.b" }) == "a.b a.b", "redact_values: 3 chars skipped")
check(har.redact_values("x%y x%y", { "x%y!" }) == "x%y x%y", "redact_values: no match")
check(har.redact_values("1 a%b. 2 a%b.", { "a%b." }) == "1 <redacted> 2 <redacted>", "redact_values: plain match (no patterns)")

print(string.format("Lua: %d passed, %d failed", passed, failed))
os.exit(failed == 0 and 0 or 1)
