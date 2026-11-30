from __future__ import annotations

import unittest

import pymupdf

from backend.app.presentations.criteria import load_profile
from backend.app.presentations.reporting import report_to_pdf


class PresentationPdfTests(unittest.TestCase):
    def result(self):
        return {
            'language': 'ru', 'outcome': 'partial', 'criteria': load_profile(),
            'snapshot': {'slides': [{'number': 1}, {'number': 2}]},
            'score': {'value': None, 'complete': False, 'coverage': 0.5},
            'summary': 'Резюме сохранённой проверки.', 'diagnostics': [],
            'structure': [{'title': 'Результаты', 'slideNumbers': [1, 2]}],
            'checks': [{
                'ruleId': 'P15', 'scope': 'deck', 'slideNumbers': [1, 2],
                'kind': 'requirement', 'status': 'uncertain',
                'explanation': 'Первоначальный спорный вывод.', 'evidenceStatus': 'rejected',
                'evidence': [{'source': 'text', 'slideNumber': 2, 'quote': 'Точная цитата <b> & данные.'}],
                'verification': {'verdict': 'rejected', 'reasons': ['Архитектурное свойство подтверждено.']},
                'validationErrors': [],
            }, {
                'ruleId': 'P13', 'scope': 'slide', 'slideNumbers': [1],
                'kind': 'recommendation', 'status': 'violation',
                'explanation': 'Перегруженность — только рекомендация.', 'evidence': [],
            }],
        }

    def text(self, content):
        with pymupdf.open(stream=content, filetype='pdf') as document:
            return len(document), '\n'.join(page.get_text() for page in document)

    def test_partial_rejected_finding_and_advice_are_distinguished(self):
        result = self.result()
        # Never display a stale numeric score for an incomplete result.
        result['score']['value'] = 93
        _, text = self.text(report_to_pdf('Презентация.pdf', result))
        self.assertIn('Проверка неполная', text)
        self.assertNotIn('93/100', text)
        self.assertIn('Исходное замечание не подтверждено', text)
        self.assertIn('Первоначальная формулировка:', text)
        self.assertIn('Архитектурное свойство подтверждено.', text)
        self.assertIn('Точная цитата <b> & данные.', text)
        self.assertIn('Рекомендации', text)
        self.assertIn('без влияния на балл', text)
        self.assertIn('P1', text)
        self.assertIn('P16', text)

    def test_long_evidence_and_explanations_flow_across_pages(self):
        result = self.result()
        check = result['checks'][0]
        check['explanation'] = ('Подробное объяснение замечания. ' * 500) + 'Конец объяснения.'
        check['evidence'][0]['quote'] = ('Исходный фрагмент слайда.\n' * 250) + 'Конец цитаты.'
        pages, text = self.text(report_to_pdf('Длинный отчёт.pdf', result))
        self.assertGreater(pages, 3)
        self.assertIn('Конец объяснения.', text)
        self.assertIn('Конец цитаты.', text)
        self.assertIn('P16', text)

    def test_english_export_and_zero_score(self):
        result = self.result()
        result.update(language='en', outcome='completed')
        result['score'].update(complete=True, value=0, requirementCoverage=1)
        result['checks'][0].update(status='violation', evidenceStatus='confirmed',
                                  verification={'verdict': 'confirmed', 'reasons': ['Confirmed finding.']})
        _, text = self.text(report_to_pdf('Example.pdf', result))
        self.assertIn('Presentation review', text)
        self.assertIn('Review completed', text)
        self.assertIn('0/100', text)
        self.assertIn('Requirement findings', text)
        self.assertIn('Recommendations', text)
