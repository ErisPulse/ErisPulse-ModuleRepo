[English](README.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-TW.md) | [日本語](README.ja.md) | [Русский](README.ru.md)

<div align="center">

<img src="https://raw.githubusercontent.com/ErisPulse/ErisPulse/main/.github/assets/ErisPulseLogo.png" width="180" alt="ErisPulse-ModuleRepo" />

# ErisPulse-ModuleRepo

**Исходный репозиторий маркетплейса модулей ErisPulse — публикация и поиск модулей / адаптеров**

<p>
  <a href="https://github.com/ErisPulse/ErisPulse/blob/main/LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue?style=for-the-badge" alt="License"></a>
  <img src="https://raw.githubusercontent.com/ErisPulse/.github/main/assets/badges/ecosystem.svg" alt="ErisPulse">
</p>

</div>

---

Модули и адаптеры сообщества включены в [`packages.json`](packages.json) и представлены онлайн в [маркетплейсе модулей](https://www.erisdev.com/#market); установка — одной командой `epsdk install`.

## Установка модулей

```bash
epsdk list-remote        # просмотр удалённого реестра
epsdk install Weather
```

Установка идёт через PyPI; номера версий в `packages.json` синхронизируются из PyPI ежедневным workflow — этот репозиторий отвечает только за включение в реестр и поиск.

## Публикация модуля

1. Завершите разработку модуля и опубликуйте его в PyPI:

   ```bash
   python -m build
   twine upload dist/*
   ```

2. Подайте заявку через [шаблон issue на включение в реестр](https://github.com/ErisPulse/ErisPulse-ModuleRepo/issues/new?template=module_submission.md): имя пакета PyPI, репозиторий исходников, категория и минимальная версия SDK.

3. После одобрения запись попадает в `packages.json` и становится доступной в маркетплейсе.

Требования: соблюдать конвенции разработки ErisPulse, приложить документацию, отсутствие проблем с лицензированием. Полный процесс — в [руководстве по публикации](https://www.erisdev.com/#docs/developer-guide/publishing.md).

## packages.json

`.github/scripts/packages_lib.py` единообразно выполняет чтение и запись (ежедневное обновление версий, подача через issue и веб-управление используют общий код), что гарантирует стабильность формата.

Ключи верхнего уровня: `modules`, `adapters`, `last_updated`, `categories`. Порядок записей — это порядок отображения в маркетплейсе: записи с `"featured": true` идут первыми, остальные — по алфавиту по имени.

| Поле | Описание |
| --- | --- |
| `package` | Имя пакета PyPI, основа для установки через CLI |
| `version` | Номер версии, синхронизируется из PyPI ежедневным workflow |
| `min_sdk_version` | Минимальная версия SDK — должна быть «голым» номером (например `2.4.6`); операторы ломают проверку версии SDK. Для адаптеров не ниже `2.7.0` |
| `repository` | URL репозитория исходников |
| `official` / `verified` | Официальное сопровождение / проверено вручную (по умолчанию считается проверенным) |
| `featured` | Попадает в рекомендованный слот со значком «рекомендовано» (необязательно) |
| `hidden` | При `true` не показывается в маркетплейсе и не учитывается в статистике (снятые с публикации записи сохраняются) |
| `category` | Номер категории модуля (1 инструменты / 2 развлечения / 3 управление / 4 уведомления / 5 AI / 6 интеграция с платформами / 7 анализ данных); хранится числом для многоязычного рендеринга |
| `tags` | Произвольные текстовые теги, по которым маркетплейс строит фильтры |
| `submitted_by` / `submitted_at` | Атрибуция подавшего заявку |

## Матрица совместимости

`compat-matrix.json` фиксирует измеренную совместимость пакет × версия SDK; инкрементально обновляется через [`compat-matrix.yml`](.github/workflows/compat-matrix.yml):

- Триггеры: ежедневно в 03:30 UTC проверка изменений PyPI (версия пакета / время загрузки, новые версии SDK включая dev); **нет изменений — нет запуска**. Еженедельно (понедельник 04:00 UTC) полное обновление conformance-уровня и уровня реальных БД. `workflow_dispatch` принимает `full` (полный перетест), `packages` (список имён пакетов через запятую), `tier` (`auto` / `smoke` / `conformance` / `storage` / `all`) и `conformance_force`.
- Охват: этап 1 — `adapters` + `drivers`; `modules` / `clis` — этап 2.
- Уровни: `smoke` — ежедневная база (смоук точки входа + заявленный порог, низкая стоимость). `conformance` запускается при смене версии пакета (измеренные версии ячеек vs `packages.json`) или еженедельно: ячейка дополнительно ставит соответствующий SDK-столбец и последний выпуск `ErisPulse-Testing`, затем по типу контейнера выполняет `assert_adapter_contract` / `assert_module_contract`; результаты пишутся в поле `conformance` ячейки и не меняют смысл `status` (`kit-unavailable`, если выпуск kit старше набора). `storage` запускается при смене версии драйвера хранилища или еженедельно: фикстуры `tests/conformance/storage` из соответствующего тега `v<version>` или `Develop/v2` репозитория SDK, DSN реальных БД из secrets, бэкенды без DSN явно skip; результаты пишутся в поле `storage` ячейки.
- Выборка: три точки — последний patch minor'а заявленного `min_sdk_version`, последний стабильный, текущий dev; без заявления — последний patch каждого из 3 последних minor'ов. При провале ячейки выполняется бисекция внутри провального интервала, максимум 2 уровня.
- Исполнение: на каждую ячейку изолированный uv venv с `ErisPulse==<sdk>` + `pkg==<ver>`; смоук точки входа (загрузка / офлайн-инстанцирование / схема ConfigClass / регистрация драйвера) плюс офлайн pytest внутри пакета (исключая `manual/`, только loopback, внешняя сеть запрещена); пакеты без тестов помечаются `no-test-suite`. Таймаут ячейки 10 минут, параллелизм 4.
- Результаты: `pass/fail/n/a/skip` + сводка + длительность коммитятся обратно в `2x`; неизменившиеся ячейки переиспользуют кэш. Ячейка, упавшая ниже объявленного пакетом `min_sdk_version`, записывается как `n/a` (informational, в сводке `below-declared-floor`) и не входит в подсчёт красных и в непрерывные интервалы; `fail` остаётся только для отказов на объявленном пороге и выше. `spans.contiguous_from` отсчитывается от объявленного порога, `spans.declaration_mismatch=true` означает, что заявленный минимум выше измеренной нижней границы непрерывных успехов (питает MIN_SDK lint).

## Ветки

`2x` — ветка по умолчанию; `1x` архивирует индекс эпохи ErisPulse v1.

## Ссылки

- [Маркетплейс модулей](https://www.erisdev.com/#market)
- [Справочник команд `epsdk`](https://www.erisdev.com/#docs/user-guide/cli-reference.md)
- [Введение в разработку модулей](https://www.erisdev.com/#docs/developer-guide/modules/getting-started.md)
- [Основной репозиторий ErisPulse](https://github.com/ErisPulse/ErisPulse)