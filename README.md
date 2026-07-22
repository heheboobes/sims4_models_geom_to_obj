# ts4mesh.py

Утилита командной строки для извлечения 3D-мешей из `.package` файлов The Sims 4
(моды, CC) и конвертации их в OBJ.

Изначально написана для извлечения мешей из WickedWhims
(`TURBODRIVER_WickedWhims_Tuning.package`), но работает с любым пакетом Sims 4,
содержащим CAS-парты.

**Возможности:**

- чтение DBPF 2.1 пакетов (индекс, zlib-распаковка ресурсов);
- список CAS-партов с именами и поиском по ключевым словам;
- извлечение GEOM-мешей, привязанных к партам (все LOD'ы);
- конвертация GEOM → OBJ (координаты, UV, нормали, полигоны);
- вырезание сабмеша по весам костей (например, только пенис из полного меша низа);
- софт-рендер PNG-превью без внешних зависимостей.

## Требования

- Python 3.8+
- `numpy` — только для подкоманд `split` / `render` и флага `--previews`
  (`pip install numpy`)

Остальное — стандартная библиотека.

## Быстрый старт

```bash
# посмотреть, какие парты есть в пакете
python ts4mesh.py parts mod.package

# найти нужные парты по ключевому слову
python ts4mesh.py parts mod.package --find penis

# извлечь меши: raw .geom + .obj + сабмеш + превью
python ts4mesh.py extract mod.package --find penis -o out --split --previews
```

Результат `extract`:

```
out/
└─ <ИмяПарта>/
   ├─ lod0_<instance>_<group>.geom   ← сырой GEOM-ресурс
   ├─ lod0_<instance>_<group>.obj    ← конвертированный меш (LOD0 = макс. детализация)
   ├─ lod0_..._front.png / _side.png ← превью (с --previews)
   ├─ lod1_* ... lod3_*              ← остальные уровни детализации
   └─ submesh/                       ← сабмеш по костям (с --split)
      └─ lod0_..._sub.obj
```

## Подкоманды

### `parts` — список CAS-партов пакета

```bash
python ts4mesh.py parts mod.package [--find слово1,слово2]
```

Показывает имя каждого CAS-парта, его instance ID и число привязанных GEOM-мешей.
`--find` фильтрует по подстроке имени (регистр не важен, несколько слов — через запятую).
Без `--find` выводит все парты.

### `extract` — извлечь меши из пакета

```bash
python ts4mesh.py extract mod.package [--find слова] [-o папка] [--split] [--previews]
              [--split-name submesh] [--cx-max 0.06] [--cz-min 0.05]
```

Для каждого подходящего CAS-парта:

1. находит связанные GEOM-ресурсы (по TGI-ссылкам внутри CASP);
2. сохраняет сырые `.geom`;
3. конвертирует каждый в `.obj`;
4. опционально вырезает сабмеш (`--split`) и рендерит превью (`--previews`).

Без `--find` извлекает меши **всех** партов пакета (может быть много).

### `geom2obj` — конвертация .geom в .obj

```bash
python ts4mesh.py geom2obj файл.geom [-o папка]
python ts4mesh.py geom2obj папка_с_geom [-o папка]
```

### `split` — вырезать сабмеш из .geom по весам костей

```bash
# авто-режим: кости, чьи вершины лежат спереди по центру тела (паховые пристрои)
python ts4mesh.py split файл.geom -o sub.obj

# явный список индексов костей
python ts4mesh.py split файл.geom --bones 14,15,19,20,21 -o sub.obj

# тюнинг авто-критерия
python ts4mesh.py split файл.geom --cx-max 0.06 --cz-min 0.05 -o sub.obj
```

Принцип: для каждой кости считается центроид вершин, где она доминирует по весу.
В авто-режиме выбираются кости с `|cx| < cx-max` и `cz > cz-min`. В сабмesh идут
вершины, у которых суммарный вес выбранных костей > 50%, и полигоны, целиком
состоящие из таких вершин.

### `render` — PNG-превью меша

```bash
python ts4mesh.py render файл.geom
python ts4mesh.py render файл.obj
```

Создаёт `<имя>_front.png` и `<имя>_side.png` (ортографические проекции,
плоское освещение, z-buffer на numpy).

## Как устроен внутри

| Компонент | Что делает |
|---|---|
| `Package` | Парсер DBPF 2.1: заголовок (индекс по смещениям 0x24/0x40), 32-байтные записи индекса, распаковка ресурсов (zlib / raw deflate). Старший бит размера записи — служебный флаг и маскируется. |
| `casp_name` | Имя CAS-парта: UTF-16LE строка, длина — uint16 по смещению 0x0C. |
| `casp_geom_refs` | TGI-ссылки внутри CASP хранятся как `[instHi u32][instLo u32][group u32][type u32]`; ищет такие 16-байтные блоки для всех GEOM-ресурсов пакета. |
| `parse_geom` | Версионно-независимый парсер GEOM: валидированный поиск заголовка `vertexCount + formatCount`, затем читает записи формата вершин по 9 байт `{usage u32, dtype u32, size u8}`. Usage: 1=position(f32×3), 2=normal(f32×3), 3=uv(f32×2), 4=boneIds(u8×4), 5=boneWeights(u8×4), 6=tangent(f32×3). Индексы: заголовок `{1 u32, indexSize u8, count u32}`, далее uint16/uint32. |
| `split_mesh` | Кластеризация вершин по доминирующей кости, выбор целевых костей, фильтр вершин по доле веса (>0.5), перенумерация. |
| `render_png` | Ортографический z-buffer растеризатор на numpy, PNG пишется через `zlib`/`struct` из stdlib. |

Формат OBJ: `v` / `vt` / `vn` / `f v/vt/vn` (общий индекс, как в GEOM).
Открывается в Blender, Maya, ZBrush и т.д.

## Пример: WickedWhims

```bash
python ts4mesh.py parts "TURBODRIVER_WickedWhims_Tuning.package" --find penis
# -> TURBODRIVER_Penis_Soft_Male / Hard_Male / Soft_Female / Hard_Female + Noir-варианты

python ts4mesh.py extract "TURBODRIVER_WickedWhims_Tuning.package" \
    --find penis -o extracted --split --previews
```

Итог (проверено): LOD0-меш низа — 3089 вершин / 5434 полигона; сабмеш пениса
с мошонкой — 1172 вершины / 2140 полигонов. WW хранит пенис как часть меша всей
нижней части тела, поэтому `--split` нужен для выделения его по весам костей.

## Ограничения

- Веса скиннинга и кости в OBJ не сохраняются (формат не поддерживает) —
  сабмеш вырезается «в лоб», без рига.
- Авто-критерий сплита (`|cx|`, `cz`) заточен под паховые пристрои в системе
  координат тела Sims; для других частей используйте `--bones` с явными индексами
  (посмотреть индексы можно в выводе `split` в авто-режиме).
- Парсер GEOM проверен на версии 14 (актуальные пакеты WW/EA); на древних
  версиях формата возможны расхождения — тогда `geom2obj` сообщит об ошибке.
