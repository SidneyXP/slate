# -*- coding: utf-8 -*-
"""Control-vector-репозитории (cvec-направители) не показываются в поиске как
скачиваемые GGUF-модели (баг-репорт Нашальника от 2026-12-15).

Контрольный вектор — служебный файл движка Strata (483 КБ - 12 МБ), он не
содержит весов модели. Пока в каталоге не было ни одного признака control-vector
(тег/файл *cvec*), такие репозитории попадали в выдачу с бейджем «gguf» и
«скачиваемой моделью». Теперь:
  * файл с токеном cvec в имени - aux (не входит в модели и не скачивается);
  * репозиторий, где ВСЕ GGUF - control-vector, исключается из поиска.

Обычные векторные дообучения (Vector, 12G-262K и т.п.) - настоящие модели и
остаются в выдаче: фильтр срабатывает только на явном control-vector.

Второй симптом той же задачи: GGUF-артефакты репозиториев со Strata-архитектурой
(strata-ple/strata) должны получать метку движка Strata, а не «llama.cpp upstream»
из таблицы квантов (TestStrataArchEngine).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "monitor"))

import slate_catalog as catalog  # noqa: E402


class TestCvecAux(unittest.TestCase):
    """cvec-файл - aux, настоящий векторный квант - нет."""

    def test_cvec_gguf_is_aux(self):
        self.assertTrue(catalog.is_aux("cvec-qwen4exp.gguf"))
        self.assertTrue(catalog.is_aux("qwen4-35b-a3b-cvec-nht.gguf"))
        self.assertTrue(catalog.is_aux(
            "control-vector-qwen4exp.gguf"))
        self.assertTrue(catalog.is_aux("lens-cvec-f32.gguf"))

    def test_plain_vector_stays_model(self):
        # PabloJuGo/Qwen4-35B-A3B-Vector12G-262K-GGUF: настоящее дообучение
        for name in ("Qwen4-35B-A3B-MTP.gguf",
                     "Qwen4-35B-A3B-UD-IQ3_XXS-00001-of-00002.gguf",
                     "vector-12g-f16.gguf"):
            self.assertFalse(catalog.is_aux(name), name)


class TestCvecRepoHidden(unittest.TestCase):
    """Чистый control-vector репозиторий не проходит фильтр скачиваемости."""

    def _row(self, siblings, tags=("gguf", "control-vector", "strata", "llama.cpp")):
        return {"id": "cjxzdzh/refusal-cvec", "tags": list(tags),
                "siblings": siblings, "downloadable_kind": "strata"}

    def test_only_cvec_repo_is_hidden(self):
        row = self._row([{"rfilename": "cvec-qwen4exp.gguf",
                          "size": 483520},
                         {"rfilename": "README.md", "size": 43728}])
        # тег strata на репозитории есть (он из экосистемы Strata) - но все
        # GGUF-файлы в нём control-vector, поэтому скачивать нечего
        self.assertEqual(catalog.downloadable_kind(row), "")

    def test_real_model_next_to_cvec_is_downloadable(self):
        row = self._row([{"rfilename": "model-IQ4_XS.gguf",
                          "size": 20 * 1024 ** 3},
                         {"rfilename": "cvec-qwen4exp.gguf",
                          "size": 483520}],
                        tags=("gguf", "control-vector"))
        self.assertEqual(catalog.downloadable_kind(row), "llama.cpp")

    def test_search_hides_pure_cvec_repo(self):
        # post-filter внутри search() (gguf_only + downloadable_kind) должен
        # убрать репозиторий, даже если HF вернул его по тегу control-vector
        old = catalog._get_json
        catalog._get_json = lambda url, timeout=20: ([{
            "id": "cjxzdzh/Qwen3.8-Flash-Next-refusal-direction-qwen4exp-cvec",
            "modelId": "cjxzdzh/refusal-cvec",
            "tags": ["gguf", "control-vector", "strata"],
            "siblings": [{"rfilename": "cvec-qwen4exp.gguf",
                          "size": 483520}],
            "downloads": 5, "likes": 1, "lastModified": "",
            "createdAt": "", "pipeline_tag": "text-generation",
            "gated": False, "private": False, "library_name": "",
        }], {})
        try:
            res = catalog.search(q="", pipeline="text-generation",
                                 gguf_only=True, engine="")
        finally:
            catalog._get_json = old
        self.assertEqual(res["items"], [])


class TestFilterHelper(unittest.TestCase):
    def test_is_pure_cvec_repo(self):
        self.assertTrue(catalog._is_pure_cvec_repo(
            [{"rfilename": "cvec-a.gguf", "size": 1},
             {"rfilename": "cvec-b.gguf", "size": 1}]))
        self.assertFalse(catalog._is_pure_cvec_repo(
            [{"rfilename": "model.gguf", "size": 1},
             {"rfilename": "cvec-a.gguf", "size": 1}]))
        # не-GGUF файлы игнорируются
        self.assertTrue(catalog._is_pure_cvec_repo(
            [{"rfilename": "README.md", "size": 1},
             {"rfilename": "cvec-a.gguf", "size": 1}]))
        # пусто / без GGUF - не чистый (там просто нечего классифицировать)
        self.assertFalse(catalog._is_pure_cvec_repo([]))
        self.assertFalse(catalog._is_pure_cvec_repo(
            [{"rfilename": "README.md", "size": 1}]))


class TestStrataArchEngine(unittest.TestCase):
    """GGUF-артефакты репозитория со Strata-архитектурой помечаются движком Strata.

    Баг-репорт Нашальника (item 36, симптом B): у Maximilian228/Qwen3.8-Flash-Next-
    NVFP4-GPTQ-Strata (arch strata-ple) кванты NVFP4/BF16 получали метку
    «llama.cpp upstream» из таблицы квантов, хотя llama.cpp такие файлы не грузит,
    и «рекомендуемый» мог выбрать их. Метка движка кванта теперь берётся из
    архитектуры репозитория, а не из таблицы квантов.
    """

    REPO = "Maximilian228/Qwen3.8-Flash-Next-NVFP4-GPTQ-Strata"

    def _detail(self, arch, siblings, tags):
        payload = {"id": self.REPO, "tags": list(tags), "siblings": siblings,
                   "gguf": {"architecture": arch},
                   "downloads": 10, "likes": 2, "lastModified": "",
                   "createdAt": "", "pipeline_tag": "text-generation",
                   "gated": False, "private": False, "library_name": ""}
        old = catalog._get_json
        catalog._get_json = lambda url, timeout=30: (payload, {})
        try:
            return catalog.detail(self.REPO)
        finally:
            catalog._get_json = old

    def test_strata_ple_repo_groups_are_strata_not_upstream(self):
        d = self._detail("strata-ple", [
            {"rfilename": "ple-fp8.gguf", "size": 51_200_000_000},
            {"rfilename": "qwen-nvfp4-gptq-dense.gguf", "size": 5_990_000_000},
            {"rfilename": "token-embd-bf16.gguf", "size": 1_270_000_000},
        ], ["gguf", "strata", "strata-ple"])
        self.assertTrue(d["groups"])
        for g in d["groups"]:
            self.assertEqual(g["engine"], "strata", g["series"])
            self.assertEqual(g["kind"], "strata", g["series"])
            self.assertFalse(g["runnable"], g["series"])
            # единый источник: движок репозитория, точный (не «по метаданным»)
            self.assertEqual(g["engine_hint"], "strata", g["series"])
            self.assertEqual(g["engine_basis"], "exact", g["series"])
        self.assertEqual(d["engine"], "strata")
        self.assertFalse(d["runnable"])
        self.assertEqual(d["downloadable_kind"], "strata")

    def test_normal_repo_keeps_llama_cpp_groups(self):
        # alesha-pro-подобный репозиторий: arch controlvector (не FOREIGN_ARCH),
        # настоящие IQ3_S-шарды + cvec-файл (cvec - aux, в группы не попадает)
        d = self._detail("controlvector", [
            {"rfilename": "Model-IQ3_S-00001-of-00002.gguf", "size": 8_000_000_000},
            {"rfilename": "Model-IQ3_S-00002-of-00002.gguf", "size": 8_000_000_000},
            {"rfilename": "qwen4-35b-a3b-cvec-nht.gguf", "size": 483_520},
        ], ["gguf", "control-vector", "strata"])
        self.assertTrue(d["groups"])
        for g in d["groups"]:
            self.assertEqual(g["engine"], "llama.cpp", g["series"])
            self.assertTrue(g["runnable"], g["series"])
            self.assertNotEqual(g["engine_hint"], "strata", g["series"])
        self.assertEqual(d["engine"], "llama.cpp")
        self.assertTrue(d["runnable"])


if __name__ == "__main__":
    unittest.main()