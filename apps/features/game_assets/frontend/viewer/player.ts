import { AnimationMixer, type AnimationAction, type AnimationClip, type Object3D } from 'three';

/** The timeline owns time, including the final sample of a looping action. */
export class Player {
  private mixer: AnimationMixer;
  private action?: AnimationAction;
  time = 0;
  playing = false;
  loop = true;
  speed = 1;

  constructor(model: Object3D) {
    this.mixer = new AnimationMixer(model);
  }

  get duration() { return this.action?.getClip().duration ?? 0; }

  select(clip?: AnimationClip, loop = true) {
    if (this.action) {
      this.action.stop();
      this.mixer.uncacheClip(this.action.getClip());
      this.action = undefined;
    }
    this.loop = loop;
    this.time = 0;
    this.playing = !!clip;
    if (clip) {
      this.action = this.mixer.clipAction(clip).play();
      this.action.paused = true;
      this.seek(0);
    }
  }

  seek(time: number) {
    if (!this.action || !Number.isFinite(time)) return;
    this.action.time = this.time = Math.max(0, Math.min(time, this.duration));
    this.mixer.update(0);
  }

  toggle() {
    if (!this.action) return;
    if (!this.playing && this.time >= this.duration) this.seek(0);
    this.playing = !this.playing;
  }

  advance(delta: number) {
    if (!this.playing || !this.duration) return;
    const next = this.time + delta * this.speed;
    if (!this.loop && next >= this.duration) this.playing = false;
    this.seek(next >= this.duration && this.loop ? next % this.duration : next);
  }

  dispose() {
    this.select();
    this.mixer.uncacheRoot(this.mixer.getRoot());
  }
}
