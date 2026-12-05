"""Forward one fixture HTTP request over Docker exec stdin, never over external networking."""
from base64 import b64decode, b64encode
from json import dump, load
from sys import stdin, stdout
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def main():
    message=load(stdin)
    path=message["path"]
    if not path.startswith(("/api/v1/","/media/")) or "\\" in path or any(ord(ch)<32 for ch in path):
        raise ValueError("Invalid fixture HTTP relay path")
    body=b64decode(message["body"],validate=True)
    if len(body)>1024*1024:
        raise ValueError("Fixture request is too large")
    headers={key:value for key,value in message["headers"].items()
             if key.lower() in {"authorization","content-type","idempotency-key","accept","cookie","origin","x-w05-fixture-fault"}}
    request=Request("http://127.0.0.1:8000"+path,body or None,headers,method=message["method"])
    try:
        response=build_opener(NoRedirect).open(request,timeout=12)
    except HTTPError as error:
        response=error
    with response:
        dump({"status":response.status,"headers":list(response.headers.items()),
              "body":b64encode(response.read()).decode("ascii")},stdout)


if __name__=="__main__":
    main()
