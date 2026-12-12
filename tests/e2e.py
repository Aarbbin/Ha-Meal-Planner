"""End-to-end test against a running Home Assistant (see README, Tests)."""
import asyncio, json, aiohttp, datetime as dt, zoneinfo
B = "http://127.0.0.1:8123"; TOK = open("/tmp/hatest/token").read()
H = {"Authorization": f"Bearer {TOK}"}
TZ = zoneinfo.ZoneInfo("Europe/London")
def ok(c, m): print(("PASS " if c else "FAIL ") + m); assert c, m

async def main():
    async with aiohttp.ClientSession(headers=H) as s:
        async def svc(name, data, resp=True):
            r = await s.post(f"{B}/api/services/meal_planner/{name}" + ("?return_response" if resp else ""), json=data)
            body = await r.text()
            return r.status, (json.loads(body) if body.startswith(("{","[")) else body)
        async def state(e):
            r = await s.get(f"{B}/api/states/{e}"); return await r.json()

        r = await s.post(B+"/api/config/config_entries/flow", json={"handler":"meal_planner"})
        f = await r.json(); ok(f.get("type")=="form", "config flow shows form")
        r = await s.post(f"{B}/api/config/config_entries/flow/{f['flow_id']}", json={"reset_day":"sunday","reset_time":"17:00:00","ai_task_entity":"ai_task.fake_ai"})
        f = await r.json(); ok(f.get("type")=="create_entry", f"config entry created")
        entry_id = f["result"]["entry_id"]
        await asyncio.sleep(2)
        st = await state("sensor.meal_plan"); a = st["attributes"]
        ok(st["state"]=="0" and a["status"]=="planning" and a["meals"]==[], f"starts empty, planning: {st['state']} {a['status']}")
        nr = dt.datetime.fromisoformat(a["next_reset"]).astimezone(TZ)
        ok(nr.weekday()==6 and (nr.hour, nr.minute)==(17,0) and nr > dt.datetime.now(TZ), f"next reset Sunday 17:00: {nr}")
        ws_start = dt.datetime.fromisoformat(a["week_start"]).astimezone(TZ)
        ok(nr - ws_start == dt.timedelta(days=7), "week_start is the previous reset")

        code, res = await svc("add_recipe", {"name":"Veggie Chilli","ingredients":["1 tin kidney beans","2 tsp chilli powder",{"name":"rice","quantity":"150","unit":"g"}],
            "steps":"Fry onions.\nAdd beans and spices.\nSimmer 20 mins.","servings":"2","total_time":35,"tags":"vegan, batch"})
        ok(code==200, f"add_recipe {code}")
        chilli = res["service_response"]["recipe"]
        ok(chilli["ingredients"][0]=={"name":"kidney beans","quantity":1,"unit":"tin","note":None}, "ingredient parse")

        code, res = await svc("import_from_url", {"url":"http://127.0.0.1:8765/recipe.html"})
        ok(code==200, f"import_from_url {code}")
        tus = res["service_response"]["recipe"]
        ok(tus["name"]=="Creamy Tuscan Chicken & Spinach" and len(tus["steps"])==3 and tus["total_time"]==25, "url recipe parsed")
        ok({"name":"olive oil","quantity":1.5,"unit":"tbsp","note":None} in tus["ingredients"], "½ fraction parsed")
        code, res = await svc("import_from_url", {"url":"http://127.0.0.1:8765/recipe.html"})
        ok(res["service_response"]["recipe"]["id"]==tus["id"], "re-importing a link updates instead of duplicating")

        code, res = await svc("import_from_photo", {"images":[{"media_content_id":"media-source://media_source/local/card-back.jpg","media_content_type":"image/jpeg"},{"media_content_id":"media-source://media_source/local/card-front.jpg","media_content_type":"image/jpeg"}], "servings":2, "add_to_week": True})
        ok(code==200, f"import_from_photo {code} {res if code!=200 else ''}")
        hoisin = res["service_response"]["recipe"]
        ok(hoisin["name"]=="Sticky Hoisin Pork Noodles" and "card-front.jpg" in hoisin["description"], "photo recipe parsed, attachment reached AI")
        ok((hoisin["image"] or "").startswith("/meal_planner_images/"), f"photo import saved a recipe photo: {hoisin['image']}")
        r = await s.get(B+hoisin["image"]); img = await r.read()
        from PIL import Image; import io
        im = Image.open(io.BytesIO(img))
        ok(r.status==200 and im.size==(500,420) and im.getpixel((250,200))[0]>150, f"dish photo taken from the 2nd photo and cropped: {im.size}")
        ok("photo_box" not in hoisin, "photo_box not stored")
        code, res = await svc("set_favourite", {"recipe_id": hoisin["id"]})
        ok(code==200 and res["service_response"]["recipe"]["favourite"] is True, "set_favourite")
        await asyncio.sleep(1.2)
        rs = await state("sensor.meal_planner_recipes")
        ok({r["name"]: r["favourite"] for r in rs["attributes"]["recipes"]}=={"Creamy Tuscan Chicken & Spinach": False, "Sticky Hoisin Pork Noodles": True, "Veggie Chilli": False}, "favourite in summaries")
        code, res = await svc("set_recipe_image", {"recipe_id": chilli["id"], "image": {"media_content_id":"media-source://media_source/local/card-front.jpg","media_content_type":"image/jpeg"}})
        ok(code==200 and res["service_response"]["recipe"]["image"].startswith("/meal_planner_images/"+chilli["id"]), "set_recipe_image")
        hoisin_image = hoisin["image"]
        await asyncio.sleep(1.5)
        st = await state("sensor.meal_plan")
        ok(st["state"]=="1" and st["attributes"]["status"]=="planning", "add_to_week adds without confirming")

        # The Done button
        await svc("set_week_meals", {"recipe_ids":[tus["id"], chilli["id"], tus["id"]]}, resp=False)
        await asyncio.sleep(1.5)
        a = (await state("sensor.meal_plan"))["attributes"]
        ok(a["status"]=="planned" and a["confirmed_at"], "Done -> planned with confirmed_at")
        ok([m["name"] for m in a["meals"]]==[tus["name"], chilli["name"]], "meals in picked order, deduplicated")
        ok(all(m["cooked"] is False for m in a["meals"]) and a["meals"][0]["steps"], "full recipes inline, cooked false")
        rs = await state("sensor.meal_planner_recipes")
        ok(rs["state"]=="3" and len(rs["attributes"]["recipes"])==3 and "description" in rs["attributes"]["recipes"][0], "recipes sensor")

        async with s.ws_connect(B+"/api/websocket") as ws:
            await ws.receive_json(); await ws.send_json({"type":"auth","access_token":TOK}); await ws.receive_json()
            n = 0
            async def call(msg):
                nonlocal n; n += 1; await ws.send_json({"id": n, **msg})
                while True:
                    m = await ws.receive_json()
                    if m.get("id")==n and m["type"]=="result": return m
            await call({"type":"subscribe_events","event_type":"meal_planner_week_reset"})
            m = await call({"type":"call_service","domain":"meal_planner","service":"set_week_meals","service_data":{"recipe_ids":["nope"]}})
            ok(not m["success"] and "nope" in m["error"]["message"], f"unknown recipe rejected: {m['error']['message']}")
            m = await call({"type":"call_service","domain":"meal_planner","service":"set_cooked","service_data":{"recipe_id":chilli["id"],"cooked":True}})
            ok(m["success"], "set_cooked")
            m = await call({"type":"call_service","domain":"meal_planner","service":"set_cooked","service_data":{"recipe_id":hoisin["id"]}})
            ok(not m["success"], "set_cooked on meal not in week rejected")
            m = await call({"type":"meal_planner/week"})
            ok(m["success"] and m["result"]["status"]=="planned" and m["result"]["meals"][1]["cooked"] is True, "ws week")
            m = await call({"type":"meal_planner/recipe","recipe_id":chilli["id"]})
            ok(m["result"]["recipe"]["name"]=="Veggie Chilli", "ws recipe")
            m = await call({"type":"call_service","domain":"meal_planner","service":"update_recipe","service_data":{"recipe_id":chilli["id"],"servings":4},"return_response":True})
            ok(m["result"]["response"]["recipe"]["servings"]==4 and len(m["result"]["response"]["recipe"]["steps"])==3, "update keeps other fields")
            # add/remove single
            await call({"type":"call_service","domain":"meal_planner","service":"add_week_meal","service_data":{"recipe_id":hoisin["id"]}})
            await call({"type":"call_service","domain":"meal_planner","service":"remove_week_meal","service_data":{"recipe_id":tus["id"]}})
            m = await call({"type":"meal_planner/week"})
            ok([x["name"] for x in m["result"]["meals"]]==["Veggie Chilli","Sticky Hoisin Pork Noodles"], "add/remove week meal")

            # Scheduled reset: move the reset to ~15 s from now
            soon = dt.datetime.now(TZ) + dt.timedelta(seconds=15)
            r = await s.post(B+"/api/config/config_entries/options/flow", json={"handler": entry_id})
            f = await r.json()
            r = await s.post(f"{B}/api/config/config_entries/options/flow/{f['flow_id']}",
                             json={"reset_day": ["monday","tuesday","wednesday","thursday","friday","saturday","sunday"][soon.weekday()],
                                   "reset_time": soon.strftime("%H:%M:%S"), "ai_task_entity": "ai_task.fake_ai"})
            ok((await r.json())["type"]=="create_entry", "options saved")
            await asyncio.sleep(2)
            a = (await state("sensor.meal_plan"))["attributes"]
            ok(a["status"]=="planned" and len(a["meals"])==2, "changing options doesn't wipe the week")
            ev = await asyncio.wait_for(ws.receive_json(), 40)
            print("event", ev["event"]["data"], "at", dt.datetime.now(TZ).strftime("%H:%M:%S"), "expected", soon.strftime("%H:%M:%S"))
            ok(ev["type"]=="event" and ev["event"]["event_type"]=="meal_planner_week_reset", "week_reset event fired")
            ok(ev["event"]["data"]["last_week"]==[chilli["id"], hoisin["id"]], f"event carries last week {chilli['id']} {hoisin['id']} {tus['id']}")
        await asyncio.sleep(1.5)
        st = await state("sensor.meal_plan"); a = st["attributes"]
        ok(st["state"]=="0" and a["status"]=="planning" and a["confirmed_at"] is None, "reset cleared week -> planning")
        ok(dt.datetime.fromisoformat(a["next_reset"]) - dt.datetime.fromisoformat(a["week_start"]) == dt.timedelta(days=7), "next reset a week later")
        rs = await state("sensor.meal_planner_recipes")
        ok(rs["attributes"]["last_week"]==[chilli["id"], hoisin["id"]], "last_week kept")

        await svc("delete_recipe", {"recipe_id":hoisin["id"]}, resp=False); await asyncio.sleep(1)
        rs = await state("sensor.meal_planner_recipes")
        ok(rs["state"]=="2" and rs["attributes"]["last_week"]==[chilli["id"]], "delete removes from library and last_week")
        r = await s.get(B+hoisin_image); ok(r.status==404, "deleting a recipe deletes its photo")
        await svc("set_week_meals", {"recipe_ids":[chilli["id"]]}, resp=False)

        # Frontend files
        for f in ["meal-planner-panel.js", "meal-plan-card.js"]:
            r = await s.get(f"{B}/meal_planner_static/{f}"); ok(r.status==200, f"{f} served")
        for step, body in [("core_config", {}), ("analytics", {}), ("integration", {"client_id": B+"/", "redirect_uri": B+"/"})]:
            await s.post(f"{B}/api/onboarding/{step}", json=body)
        async with s.ws_connect(B+"/api/websocket") as ws:
            await ws.receive_json(); await ws.send_json({"type":"auth","access_token":TOK}); await ws.receive_json()
            await ws.send_json({"id":1,"type":"lovelace/resources"}); m = await ws.receive_json()
            ok(any(r["url"].startswith("/meal_planner_static/meal-plan-card.js") and r["type"]=="module" for r in m["result"]), "card added as a dashboard resource")
            await ws.send_json({"id":2,"type":"get_panels"}); m = await ws.receive_json()
            p = m["result"].get("meal-planner")
            ok(p and p["title"]=="Meals" and p["config"]["_panel_custom"]["name"]=="meal-planner-panel", "Meals sidebar panel registered")
        print("ALL DONE")
asyncio.run(main())
