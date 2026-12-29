import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';
const source = await readFile(new URL('../src/presentations/reportState.ts', import.meta.url), 'utf8');
const { outputText } = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } });
const { scoreView, scoreReason, checkExplanation } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString('base64')}`);

test('legacy result and zero score are supported; stale scores are withheld', () => {
  assert.equal(scoreView({outcome:'completed',score:{value:0}}).value,0);
  assert.equal(scoreView({outcome:'partial',score:{value:93}}).value,null);
  assert.equal(scoreView({outcome:'completed',score:{value:93,complete:false}}).value,null);
});
test('conditional range and blocking reasons survive into the view', () => {
  const result={outcome:'partial',score:{value:null,range:{lower:60,upper:80},blockedReasons:['uncertain_requirements']}};
  assert.deepEqual(scoreView(result).range,{lower:60,upper:80});
  assert.deepEqual(scoreView(result).reasons,['uncertain_requirements']);
  assert.match(scoreReason('uncertain_requirements',true),/uncertain/);
  assert.match(scoreReason('cross_criterion_conflict',false),/конфликт/);
});
test('old rejected accusation is not displayed as the current decision', () => {
  const check={explanation:'False accusation.',evidenceStatus:'rejected',verification:{reasons:['Source disproves the claim.']}};
  assert.doesNotMatch(checkExplanation(check,true),/False accusation/);
  assert.match(checkExplanation(check,true),/Source disproves/);
  assert.equal(checkExplanation({...check,explanation:'Needs manual review.',reviewDecisions:[{}]},true),'Needs manual review.');
});
test('requirement conflict suppresses a stale final score independently of old completion flags', () => {
  const result={outcome:'completed',score:{value:95,complete:true},checks:[{kind:'requirement',conflictIds:['c1']}]};
  assert.equal(scoreView(result).value,null);
  assert.deepEqual(scoreView(result).reasons,['cross_criterion_conflict']);
});
