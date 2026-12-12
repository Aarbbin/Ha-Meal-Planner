"""Fake AI Task entity for testing photo import."""
from homeassistant.components.ai_task import AITaskEntity, AITaskEntityFeature, GenDataTaskResult

class FakeAI(AITaskEntity):
    _attr_name = "Fake AI"
    _attr_unique_id = "fake_ai_1"
    _attr_supported_features = AITaskEntityFeature.GENERATE_DATA | AITaskEntityFeature.SUPPORT_ATTACHMENTS
    async def _async_generate_data(self, task, chat_log):
        files = [a.path.name for a in task.attachments or []]
        assert all(a.path.exists() for a in task.attachments), "attachment missing"
        assert "JSON" in task.instructions and "photo_box" in task.instructions
        text = ('Sure! Here is the recipe:\n```json\n{"name": "Sticky Hoisin Pork Noodles", '
                '"description": "Read from ' + ",".join(files) + '", "prep_time": 10, "total_time": 25, "servings": 2, '
                '"tags": ["quick"], "ingredients": [{"name": "pork mince", "quantity": 240, "unit": "g", "note": null}, '
                '{"name": "hoisin sauce", "quantity": 1, "unit": "sachet", "note": null}], '
                '"steps": ["Boil the kettle.", "Fry the pork.", "Toss with noodles and hoisin."], "photo_image": ' + str(files.index(next(f for f in files if "front" in f)) if any("front" in f for f in files) else "null") + ', "photo_box": [0.5, 0, 1, 0.6]}\n```')
        return GenDataTaskResult(conversation_id=chat_log.conversation_id, data=text)

async def async_setup(hass, config):
    await hass.data["ai_task"].async_add_entities([FakeAI()])
    return True
