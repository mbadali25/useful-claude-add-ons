param([string]$Script, [string]$Cases, [string]$Results)

if ($PSVersionTable.PSVersion.ToString(2) -ne '5.1') { throw 'Expected Windows PowerShell 5.1' }
Add-Type -ErrorAction Stop -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Dynamic;
using System.Management.Automation;

public class VisioRecorder : DynamicObject {
    public static List<object[]> Calls;
    static string[] failures;
    static int apps, objects;
    readonly string path;

    VisioRecorder(string name) { path = name; }
    // Quit must not add a second value to Test-Visio's pipeline.
    sealed class VoidResult : VisioRecorder, System.Collections.IEnumerable {
        public VoidResult(string name) : base(name) {}
        public System.Collections.IEnumerator GetEnumerator() { yield break; }
    }
    public static void Reset(string[] fail) {
        Calls = new List<object[]>();
        failures = fail;
        apps = objects = 0;
    }
    public static VisioRecorder Create(string progId) {
        Calls.Add(new object[] {"create", progId});
        return new VisioRecorder("app" + ++apps);
    }
    static object Value(object value) {
        if (value is PSObject) value = ((PSObject)value).BaseObject;
        var obj = value as VisioRecorder;
        return obj == null ? value : new Dictionary<string,string> {{"object", obj.path}};
    }
    void Check(string name) {
        if (Array.IndexOf(failures, name) >= 0) throw new Exception("failed " + name);
    }
    object Result(string name) {
        Check(name);
        if (name == "Version") return "16.0";
        if (name == "Quit") return new VoidResult("o" + ++objects);
        return new VisioRecorder("o" + ++objects);
    }
    public override bool TryGetMember(GetMemberBinder b, out object result) {
        Calls.Add(new object[] {"get", path, b.Name});
        result = Result(b.Name);
        return true;
    }
    public override bool TryInvokeMember(InvokeMemberBinder b, object[] args, out object result) {
        Calls.Add(new object[] {"call", path, b.Name, Array.ConvertAll(args, Value)});
        result = Result(b.Name);
        return true;
    }
    public override bool TrySetMember(SetMemberBinder b, object value) {
        Calls.Add(new object[] {"put", path, b.Name, Value(value)});
        Check(b.Name);
        return true;
    }
}
'@

function New-Object {
    if ($args[0] -eq '-ComObject' -and $args[1] -eq 'Visio.Application') {
        if (-not $case.visio) { throw 'Visio unavailable' }
        return [VisioRecorder]::Create($args[1])
    }
    Microsoft.PowerShell.Utility\New-Object @args
}

$batch = ConvertFrom-Json -InputObject ([IO.File]::ReadAllText($Cases))
$rows = foreach ($case in $batch) {
    Set-Location -LiteralPath $case.cwd -ErrorAction Stop
    [VisioRecorder]::Reset([string[]]$case.fail)
    $named = @{}
    $paths = @()
    for ($i = 0; $i -lt $case.args.Count; $i++) {
        $arg = $case.args[$i]
        if ($arg -eq '-Detect') { $named.Detect = $true }
        elseif ($arg.StartsWith('-')) { $named[$arg.Substring(1)] = $case.args[++$i] }
        else { $paths += $arg }
    }
    $lines = @()
    $errors = @()
    $LASTEXITCODE = 0
    & $Script @named @paths 2>&1 | ForEach-Object {
        if ($_ -is [Management.Automation.ErrorRecord]) { $errors += $_.ToString() }
        # Void COM methods leave synthetic objects on the success stream.
        elseif ($_ -isnot [VisioRecorder]) { $lines += [string]$_ }
    }
    @{code=$LASTEXITCODE; out=$lines; err=$errors; calls=[VisioRecorder]::Calls}
}
$json = ConvertTo-Json -InputObject @($rows) -Depth 16 -Compress -ErrorAction Stop
[IO.File]::WriteAllText($Results, $json, [Text.UTF8Encoding]::new($false))
