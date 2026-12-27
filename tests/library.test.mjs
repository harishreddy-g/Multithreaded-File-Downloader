import test from 'node:test';
import assert from 'node:assert/strict';
import {libraryView} from '../web/library.mjs';

const jobs = [
  {id:'a', name:'Track 10.mp3', category:'audio', host:'media.test', state:'complete',
   size:500, outputSize:10, created:1, completed:5},
  {id:'b', name:'Track 2.mp3', category:'audio', host:'media.test', state:'complete',
   size:50, outputSize:50, created:2, completed:3},
  {id:'c', name:'Photo.png', category:'image', host:'media.test', state:'queued', size:-1, created:4},
  {id:'d', name:'Clip.mp4', category:'video', host:'local', state:'active', size:100, created:6},
  {id:'e', name:'Empty.txt', category:'document', host:'local', state:'paused', size:0, created:7}
];
const view = filters => libraryView(jobs,{tab:'all',category:'all',order:'newest',query:'',...filters});
const ids = order => view({order}).results.map(job=>job.id).join('');

test('A transfer waiting for its connection remains in the active tab',()=>{
  const waiting = [{...jobs[3],state:'waiting'}];
  const filters = {tab:'active',category:'all',order:'newest',query:''};
  assert.equal(libraryView(waiting,filters).results.length,1);
  assert.equal(libraryView(waiting,{...filters,tab:'paused'}).results.length,0);
});

test('Date uses the completion date when available and otherwise the added date',()=>{
  assert.equal(ids('newest'),'edacb');
  assert.equal(ids('oldest'),'bcade');
});
test('Size uses the finished output and places unknown lengths last in either direction',()=>{
  assert.equal(ids('largest'),'dbaec');
  assert.equal(ids('smallest'),'eabdc');
});
test('Name sorting is numeric and sorting by category also orders filenames',()=>{
  assert.equal(ids('az'),'decba');
  assert.equal(ids('za'),'abced');
  assert.equal(ids('category'),'baecd');
  assert.equal(jobs.map(j=>j.id).join(''),'abcde');
});
test('Category counts reflect search and status independently of the selected category',()=>{
  const {results,counts} = view({query:' MEDIA.test ',category:'audio'});
  assert.deepEqual(counts,{all:3,audio:2,image:1});
  assert.deepEqual(results.map(j=>j.id),['a','b']);
  assert.deepEqual(view({tab:'active'}).counts,{all:2,image:1,video:1});
  assert.deepEqual(view({tab:'complete',query:'track 2'}).counts,{all:1,audio:1});
  assert.deepEqual(view({tab:'paused',category:'audio'}).results,[]);
});
