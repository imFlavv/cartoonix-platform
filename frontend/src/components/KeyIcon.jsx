// Mystery Box key icon.
export const KeyIcon = ({ className = "h-4 w-4", ...props }) => (
  <img src="/nix/key.png" alt="Event Key" draggable={false} className={`${className} object-contain select-none`} {...props} />
);

export default KeyIcon;
