from copy import deepcopy
import unittest

import pymupdf

from backend.app.presentations.revision_plan import revision_plan
from backend.app.presentations.plan_pdf import plan_to_pdf


def check(text, rule='P11', **kwargs):
    return dict(dict(id=rule + ':deck', ruleId=rule, scope='deck', slideNumbers=[1, 2, 3],
                     status='violation', kind='requirement', explanation=text,
                     evidence=[dict(source='text', slideNumber=2, blockId='b', quote='X < Y & Z')]), **kwargs)


def result(*checks):
    return dict(outcome='completed', language='ru', checks=list(checks),
                snapshot={'slides': [dict(number=n, text='') for n in (1, 2, 3)]})


class PlanTests(unittest.TestCase):
    def test_exact_repeat_tracks_locations_and_all_sources_without_mutation(self):
        row = check('Слайд 1. Сверьте результат.')
        row['additionalFindings'] = [dict(id='second', status='violation',
            evidence=[dict(slideNumber=3, quote='Other')], explanation='Слайд 3. Сверьте результат.')]
        original = result(row)
        before = deepcopy(original)
        cards = revision_plan(original)['cards']
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]['targets'], [1, 3])
        self.assertEqual(cards[0]['sources'], [2, 3])
        self.assertEqual(len(cards[0]['items']), 2)
        self.assertEqual(original, before)
        self.assertEqual(len(revision_plan(original, group=False)['cards']), 2)

    def test_shared_location_and_metric_do_not_merge_subjects(self):
        for a, b in [('для модели классификации', 'для модели сегментации'),
                     ('для Encoder', 'для Decoder')]:
            row = check(f'Слайд 2. Поясните значение точности 0,87 {a} и ограничения этой оценки.')
            row['additionalFindings'] = [dict(id='other', status='violation', evidence=row['evidence'],
                explanation=row['explanation'].replace(a, b))]
            self.assertEqual(len(revision_plan(result(row))['cards']), 2)

    def test_distinct_primary_decisions_and_visual_pages_remain_separate(self):
        a = check('Сравнение моделей не подтверждает улучшение качества классификации и скорости.')
        b = check('Сравнение моделей не подтверждает улучшение качества классификации и точности.', 'P15')
        self.assertEqual(len(revision_plan(result(a, b))['cards']), 2)
        visuals = [check('Подписи осей не читаются.', 'P12', scope='slide', id=f'P12:{n}', slideNumbers=[n])
                   for n in (1, 2)]
        self.assertEqual(len(revision_plan(result(*visuals))['cards']), 2)

    def test_no_promotion_of_uncertainty_advice_or_conflicts(self):
        row = check('Текст', status='pass', additionalFindings=[
            dict(id=k, explanation='Слайд 2. Укажите условия.', evidence=[dict(slideNumber=2)], status=k)
            for k in ('uncertain', 'recommendation', 'violation')])
        data = result(row, check('Сбой', 'P3', status='not_checked'), check('Есть конфликт', 'P4', conflictIds=['x']))
        plan = revision_plan(data)
        self.assertTrue(plan['incomplete'])
        self.assertCountEqual([c['section'] for c in plan['cards']], ['fix', 'review', 'review', 'advice', 'missing'])

    def test_scoped_introduction_and_missing_anchor_are_review_questions(self):
        original = result(check('Слайд 1. Подтвердите результат.', 'P15'), check('Обоснование.', 'P3', evidence=[]))
        original['slides'] = [dict(number=1, analysis={'types': ['Постановка проблемы']})]
        self.assertEqual([x['section'] for x in revision_plan(original)['cards']], ['review', 'review'])
        original['slides'][0]['analysis']['types'].append('Результаты')
        self.assertEqual(revision_plan(original)['cards'][0]['section'], 'fix')

    def test_only_verified_repetitions_link_back_to_source(self):
        ref = dict(slideNumber=3, source='image', imageId='s3-abcdef', observation='В итогах «проверка завершена».')
        note = dict(relation='supports', slideNumber=3, explanation='Тезис повторяется.', evidence=[ref])
        data = result(check('Проверка', verification={'imageNotes': [note]}))
        page = data['snapshot']['slides'][2]
        page.update(text='Проверка завершена', image=dict(width=100, height=100, sha256='abcdef'))
        def linked():
            return revision_plan(data)['cards'][0]['repeats']
        self.assertEqual(linked(), [ref])
        ref['imageId'] = 'another'
        self.assertEqual(linked(), [])
        ref['imageId'] = 's3-abcdef'
        page['text'] = 'Другая строка'
        self.assertEqual(linked(), [])

    def test_recover_only_validated_details_at_their_original_status(self):
        data = result(check('Основной вопрос', primaryFindingId='new', additionalFindings=[
            dict(id='prior:P11:deck', status='uncertain', explanation='Вопрос', evidence=[])]))
        alias = dict(ruleId='P11', status='recommendation', explanation='Пример',
                     validatedEvidence=[dict(slideNumber=1)], duplicateOf={'findingId':'primary:P11:deck'})
        trace = {'findings': {'a':alias, 'b':dict(alias, status='rejected'), 'c':dict(alias, validatedEvidence=[]),
                              'd':dict(alias, duplicateOf={'findingId':'unknown'})}}
        cards = revision_plan(data, trace=trace)['cards']
        self.assertNotIn('details', cards[0])
        self.assertEqual([(i['id'], i['status']) for i in cards[1]['details']], [('a','recommendation')])

    def test_long_pdf_text_markup_and_rejected_assertions(self):
        data = result(check('Подробности <x> & y. ' * 600 + 'Конец объяснения.'),
                      check('Устаревшее обвинение', 'P14', evidenceStatus='rejected',
                            verification=dict(reasons=['Претензия снята.'])))
        with pymupdf.open(stream=plan_to_pdf('test.pdf', data), filetype='pdf') as pdf:
            text = ' '.join(p.get_text() for p in pdf)
            self.assertGreater(len(pdf), 2)
        self.assertIn('Конец объяснения.', text)
        self.assertIn('Претензия снята.', text)
        self.assertNotIn('Устаревшее обвинение', text)
        self.assertIn('<x> & y', text)

    def test_empty_english_result_has_no_score(self):
        with pymupdf.open(stream=plan_to_pdf('name', dict(result(), language='en')), filetype='pdf') as pdf:
            text = pdf[0].get_text()
        self.assertIn('No edits recorded', text)
        self.assertNotIn('100', text)
