import json, sys, asyncio, aiohttp
B = "http://127.0.0.1:8123"
async def main():
    async with aiohttp.ClientSession() as s:
        cid = B + "/"
        r = await s.post(B+"/api/onboarding/users", json={"client_id": cid, "name":"T","username":"t","password":"testpass123","language":"en"})
        code = (await r.json())["auth_code"]
        r = await s.post(B+"/auth/token", data={"grant_type":"authorization_code","code":code,"client_id":cid})
        tok = (await r.json())["access_token"]
        open("/tmp/hatest/token","w").write(tok)
        print("token ok")
asyncio.run(main())
