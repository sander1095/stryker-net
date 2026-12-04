namespace Stryker.Configuration.Options.Inputs;

public class NoBuildInput : Input<bool?>
{
    public override bool? Default => false;

    protected override string Description => "Skip the initial build. The projects must already be built with the same configuration, platform and target framework Stryker uses (for example by a previous `dotnet build` step in CI).";

    public bool Validate() => SuppliedInput == true;
}
