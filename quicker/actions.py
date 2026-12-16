"""Generate local Quicker 1.x XActions without cloning exported user actions."""
import json

# Menu keys are compared with fixed strings. No selected text or other user
# input is concatenated into a command line.
MENUS = {
    "AIOcr": [
        ("截图识别", "capture"), ("连续截图", "multi"), ("带提示词截图", "prompt"),
        ("识别剪贴板图片", "clipboard"), ("打开本地图片", "file"), ("模型与设置", "settings")],
}


def step(key, note, children=None, **options):
    return dict(StepRunnerKey="sys:" + key, Note=note, IfSteps=children,
                InputParams={k: dict(Value=v, VarKey=None) for k, v in options.items()},
                OutputParams={}, ElseSteps=None, Disabled=False, Collapsed=False, DelayMs=0)


def action(kind):
    entries = MENUS[kind]
    steps = []
    for i, (caption, key) in enumerate(entries):
        condition = '{quicker_in_param} == "' + key + '"'
        if not i:
            condition = 'string.IsNullOrEmpty({quicker_in_param}) || ' + condition
        body = []
        if key in ('selection', 'translate', 'capture', 'multi', 'prompt'):
            body.append(step('restoreActiveWindow', '恢复原窗口'))
        body.append(step('run', caption, path='@ENGINE@', arg='--' + key, runas='0',
                         waitExit='0', activateWindowIfRunning='0', windowStyle='0', stopIfFail='1'))
        steps.append(step('simpleIf', caption, body, condition='$= ' + condition))
    program = dict(LimitSingleInstance=False, SummaryExpression="", SubPrograms=[], Variables=[], Steps=steps)
    return dict(ActionType=24, Title='AI截图OCR', Description='AIOcr · '+entries[0][0],
                UseTemplate=False, AutoUpdate=False, SkipCheckUpdate=True, EnableEvaluateVariable=True,
                TemplateId=None, TemplateRevision=0, Children=[], SharedActionId=None, Icon='previmg:icon.png',
                ContextMenuData='\r\n'.join(label+'|'+key for label, key in entries),
                Data=json.dumps(program, ensure_ascii=False, separators=(',', ':')))
