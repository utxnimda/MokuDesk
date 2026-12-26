import { describe, expect, it } from 'vitest';
import { Feedback, validSnapshot } from '../../apps/framework/frontend/src/companions/feedback';
import { smartDefaults, smartPreset, type SmartEvent, type SmartSnapshot } from '../../apps/framework/frontend/src/companions/smart';

const settings={...smartDefaults(),enabled:true};
const context={visible:true,fullscreen:false,locked:false,panelVisible:false};
const event:SmartEvent={id:'1',messageId:'m1',topicId:'t',kind:'proactive',title:'主动',text:'想看看星空吗',at:1};
const result:SmartEvent={id:'trip',kind:'share',source:'bilibili',shared:true,title:'星空',text:'发现了星星',at:2};
function snapshot(...events:SmartEvent[]):SmartSnapshot{
  return {v:1,name:'伙伴',topicId:'t',summary:'',topics:[],messages:[],events};
}
function setup(){
  const q=new Feedback();
  q.update(snapshot(),context,settings,0);
  return q;
}
describe('桌面反馈分发',()=>{
  it('keeps a visible bubble through appearance edits but folds it on mute or a channel change',()=>{
    for(const patch of [{muteUntil:300}, {levels:smartPreset('quiet')}, {mutedSources:['bilibili']}]){
      const q=setup();
      q.update(snapshot(result),context,settings,1);
      q.applyPreferences(context,{...settings,chatOpacity:50,panelWidth:510},2);
      expect(q.bubble).toEqual(result);
      q.applyPreferences(context,{...settings,...patch},3);
      expect(q.bubble).toBeNull();
    }
  });
  it('does not replay history, including after changing or removing a linked message',()=>{
    const q=new Feedback();
    q.update(snapshot({...result,messageId:'share'}),context,settings,0);
    q.update(snapshot(result),context,settings,1);
    expect(q.unread.size).toBe(0);
  });
  it('merges a shared activity and a chat notification, and folding leaves it unread',()=>{
    const q=setup();
    const s=snapshot(event,{...event,id:'linked'});
    q.update(s,context,settings,1);
    expect(q.bubble?.id).toBe('1');
    expect(q.unread.size).toBe(1);
    q.fold('1');
    expect(q.pet(s,context,settings,2)).toMatchObject({bubble:null,count:1});
    q.read('1');
    q.update(s,context,settings,3);
    expect(q.unread.size).toBe(0);
  });
  it('tracks one trip in place and still notifies at completion',()=>{
    const q=setup();
    const live={...result,kind:'outing' as const,stage:'浏览'};
    const s={...snapshot(),live};
    q.update(s,context,settings,1);
    expect(q.pet(s,context,settings,1)).toMatchObject({thinking:true,status:'星空 · 浏览'});
    q.update(snapshot(result),context,settings,2);
    expect(q.bubble).toEqual(result);
    expect(q.unread.size).toBe(1);
  });
  it('honors sharing and source controls',()=>{
    for(const p of [settings,{...settings,unshared:true,mutedSources:['bilibili']}]){
      const q=setup();
      q.update(snapshot({...result,shared:false}),context,p,1);
      expect(q.unread.size).toBe(0);
    }
    const q=setup();
    q.update(snapshot({...result,shared:false}),context,{...settings,unshared:true},1);
    expect(q.bubble?.id).toBe('trip');
  });
  it('never replaces an open window or duplicates a read chat',()=>{
    const q=setup();
    q.update({...snapshot(event),readingTopicId:'t'},context,settings,1);
    expect(q.unread.size).toBe(0);
    const open=q.update(snapshot(result),{...context,panelVisible:true},settings,2);
    expect(open).toBeUndefined();
    expect(q.bubble).toBeNull();
    expect(q.unread.size).toBe(1);
  });
  it.each([{...context,fullscreen:true},{...context,visible:false},{...context,locked:true}])('holds notifications and never replays them on return',ctx=>{
    const q=setup();
    q.update(snapshot(event),ctx,settings,1);
    expect(q.pet(snapshot(event),ctx,settings,1)).toMatchObject({count:0,bubble:null});
    q.update(snapshot(event),context,settings,2);
    expect(q.pet(snapshot(event),context,settings,2)).toMatchObject({count:1,bubble:null});
  });
  it('does not show message text for private previews or auto-open their panel',()=>{
    const q=setup();
    const p={...settings,privacy:true};
    q.update(snapshot(event),context,p,1);
    expect(q.pet(snapshot(event),context,p,1).bubble?.text).not.toContain(event.text);
    const a=setup();
    expect(a.update(snapshot(event),context,{...p,levels:smartPreset('active')},1)).toBeUndefined();
    expect(a.unread.size).toBe(1);
  });
  it('preserves direct results during automatic cooldown',()=>{
    const q=setup();
    q.update(snapshot(event),context,settings,1);
    q.fold();
    q.update(snapshot(result),context,settings,2);
    expect(q.bubble).toBeNull();
    q.update(snapshot({...event,id:'ans',messageId:'m2',kind:'reply'}),context,settings,3);
    expect(q.bubble?.id).toBe('ans');
  });
  it('offers at most one highest-priority auto window and respects mute',()=>{
    const q=setup();
    const p={...settings,levels:smartPreset('active')};
    const s=snapshot(result,event);
    expect(q.update(s,context,p,1)).toEqual(event);
    expect(q.update(s,context,p,2)).toBeUndefined();
    expect(setup().update(s,context,{...p,muteUntil:100},3)).toBeUndefined();
    expect(validSnapshot(s)).toBe(true);
    expect(validSnapshot({...s,events:[{} as SmartEvent]})).toBe(false);
  });
});
