from sqlalchemy import select, func
from test_bot_flow import env, send, choose, callback, message
from test_model_preview import labels
from apix_max.db import BotFlowState, GenerationJob
from apix_max.wallet import Wallet


def test_generic_back_at_input_and_quote_preserves_draft_and_invalidates_launch(env):
    store, uid, _ = env
    page = send(env, message('/photo'))
    page = send(env, callback(choose(page, 'QA Image')))
    page = send(env, callback(choose(page, '9:16')))
    page = send(env, message('Сохранить текст'))
    assert '← Назад' in labels(page)
    before = Wallet(store).balance(uid)
    page = send(env, callback(choose(page, 'Проверить цену')))
    launch = choose(page, 'Запустить')
    page = send(env, callback(choose(page, '← Назад')))
    assert 'Промпт: 15/10000' in page['text']
    with store.transaction() as s:
        draft = s.get(BotFlowState, uid).data
        assert draft['prompt'] == 'Сохранить текст'
        assert draft['params']['aspect_ratio'] == '9:16'
        assert draft['quote'] is None
    assert 'устарела' in send(env, callback(launch))['text']
    assert Wallet(store).balance(uid) == before
    with store.transaction() as s:
        assert s.scalar(select(func.count()).select_from(GenerationJob)) == 0


def test_native_photo_and_video_menus_back_returns_create_and_retains_photo_draft(tmp_path):
    from fastapi.testclient import TestClient
    from apix_max.app import Settings, create_app
    from apix_max.auth import Identity
    from apix_max.db import Store
    from test_foundation import TOKEN, SECRET
    url = 'sqlite:///' + str(tmp_path / 'native-back.db')
    store = Store(url)
    store.initialize_local_schema()
    with store.transaction() as s:
        uid = store.get_or_create(s, Identity(1, 'QA', '', None, 'ru')).id
    with TestClient(create_app(Settings(url,TOKEN,'test_max_bot',SECRET),
                               store,bot_flows_enabled=True,test_model_preview_enabled=True)) as c:
        bot = store, uid, c
        page = send(bot, message('/photo'))
        stale = choose(page, '🍌 Nano Banana 3')
        page = send(bot, callback(choose(page, '← Назад')))
        assert 'Что будем создавать?' in page['text']
        assert 'устарела' in send(bot, callback(stale))['text']
        page = send(bot, message('/video'))
        page = send(bot, callback(choose(page, '← Назад')))
        assert 'Что будем создавать?' in page['text']
        page = send(bot, callback(choose(page, '🖼 Изображение')))
        page = send(bot, callback(choose(page, '🍌 Nano Banana 3')))
        page = send(bot, message('Не терять описание'))
        page = send(bot, callback(choose(page, '📎 Референсы')))
        page = send(bot, callback(choose(page, '➕ Добавить тестовый слот')))
        page = send(bot, callback(choose(page, '← Назад')))
        with store.transaction() as s:
            original = s.get(BotFlowState, uid).data
        old_clear = choose(page, 'Очистить промпт')
        page = send(bot, callback(choose(page, '← Назад')))
        assert 'Что будем создавать?' in page['text']
        assert 'устарела' in send(bot, callback(old_clear))['text']
        page = send(bot, message('/resume'))
        assert 'Не терять описание' in page['text']
        with store.transaction() as s:
            restored = s.get(BotFlowState, uid).data
            for key in ('draft_id','model','prompt','params','planned_refs'):
                assert restored[key] == original[key]
            assert s.scalar(select(func.count()).select_from(GenerationJob)) == 0
        assert Wallet(store).balance(uid) == 0
